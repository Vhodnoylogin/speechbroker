// Submit synthetic answers through the public ABI. No model or capture thread starts.
#include "Loc.h"
#include "models/ModelHost.h"

#include <cstdio>
#include <limits>
#include <string>

namespace
{
	std::int32_t SPEECHBROKERVOICE_CALL Start(void*) { return SPEECHBROKERVOICE_OK; }
	void SPEECHBROKERVOICE_CALL Stop(void*) {}
	std::int32_t SPEECHBROKERVOICE_CALL Submit(void*, const SpeechBrokerVoiceRequest*)
	{
		return SPEECHBROKERVOICE_REFUSED;
	}
}

int main()
{
	Voice::Loc::Load({}, "english");
	auto& host = Voice::Models::Host::Get();
	host.Configure({}, {}, {});
	const auto* api = Voice::Models::Host::Table();
	SpeechBrokerVoiceModelInfo info{};
	info.structBytes = sizeof(info);
	info.abiVersion = SPEECHBROKERVOICE_MODEL_ABI_VERSION;
	info.id = "answer-test";
	info.name = "Answer test";
	info.language = "ru";
	info.kind = SPEECHBROKERVOICE_KIND_CHILD;
	SpeechBrokerVoiceModel model{};
	model.structBytes = sizeof(model);
	model.Start = Start;
	model.Stop = Stop;
	model.Submit = Submit;
	SpeechBrokerVoiceSession session{};
	session.structBytes = sizeof(session);
	if (api->Register(&info, &model, &session) != SPEECHBROKERVOICE_OK) {
		return 2;
	}

	SpeechBrokerVoiceFragment piece{};
	piece.text = "Проверка.";
	piece.endMs = 200;
	piece.score = 0.8f;
	piece.endsSentence = -1;
	piece.lastWordProb = piece.noSpeechProb = -1.0f;
	piece.words = piece.medianGapMs = -1;
	SpeechBrokerVoiceAnswer answer{};
	answer.structBytes = sizeof(answer);
	answer.abiVersion = session.abiVersion;
	answer.utteranceId = 1;
	answer.status = SPEECHBROKERVOICE_OK;
	answer.fragmentCount = 1;
	answer.fragmentStride = sizeof(piece);
	answer.fragments = &piece;
	// Complete validates each field before looking for a collector. A lawful
	// answer reaches that lookup and is stale, since the host never began.
	int failures = 0;
	auto check = [&](const char* field, std::int32_t expected) {
		auto result = api->Complete(session.handle, &answer);
		if (result != expected) {
			std::fprintf(stderr, "%s: got %d, expected %d\n", field, result, expected);
			++failures;
		}
	};
	check("unknown signs", SPEECHBROKERVOICE_STALE);
	auto bad = [&](const char* field, auto& value, auto invalid) {
		const auto saved = value;
		value = invalid;
		check(field, SPEECHBROKERVOICE_MALFORMED);
		value = saved;
	};
	bad("latency", answer.latencyMs, -1);
	bad("stride", answer.fragmentStride, 0u);
	bad("start", piece.startMs, 201);
	bad("score", piece.score, -1.0f);
	bad("score", piece.score, 1.2f);
	bad("score", piece.score, std::numeric_limits<float>::quiet_NaN());
	bad("last word", piece.lastWordProb, std::numeric_limits<float>::infinity());
	bad("no speech", piece.noSpeechProb, -0.1f);
	bad("ends sentence", piece.endsSentence, 2);
	bad("median gap", piece.medianGapMs, -2);
	bad("words", piece.words, -2);
	piece.score = 1.0f;
	piece.noSpeechProb = 0.0f;
	piece.lastWordProb = 1.0f;
	check("valid bounds", SPEECHBROKERVOICE_STALE);
	api->Unregister(session.handle);

	// A missing NUL in the first 4096 bytes still leaves space for one
	// terminator. The character crossing the boundary cannot be split.
	const std::string prefix(SPEECHBROKERVOICE_MAX_STRING_BYTES - 3, 'x');
	const auto overlong = prefix + "🎤";
	info.id = overlong.c_str();
	if (api->Register(&info, &model, &session) != SPEECHBROKERVOICE_OK) {
		return 3;
	}
	bool found = false;
	for (const auto& report : host.Report()) {
		found |= report.id == prefix;
	}
	api->Unregister(session.handle);
	if (!found) {
		std::fputs("Model ID is not a complete bounded UTF-8 string\n", stderr);
		return 4;
	}
	return failures ? 1 : 0;
}
