// Offline ABI smoke test. Pass the installed model directory and 16 kHz mono float32 PCM.
#include "ModelShim.h"
#include <fstream>
#include <iostream>

namespace {
	SpeechBrokerVoiceModel callbacks{};
	std::mutex gate;
	std::condition_variable completed;
	std::vector<int> results;
	std::string text;

	int32_t Register(const SpeechBrokerVoiceModelInfo* info, const SpeechBrokerVoiceModel* model,
		SpeechBrokerVoiceSession* session)
	{
		if (info->kind != SPEECHBROKERVOICE_KIND_INPROCESS) return SPEECHBROKERVOICE_REFUSED;
		callbacks = *model;
		session->handle = 1;
		session->abiVersion = info->abiVersion;
		session->maxRequestSamples = 320000;
		session->format.sampleRate = 16000;
		session->format.channels = 1;
		session->format.sampleFormat = SPEECHBROKERVOICE_FMT_FLOAT32;
		return SPEECHBROKERVOICE_OK;
	}

	int32_t Complete(SpeechBrokerVoiceHandle, const SpeechBrokerVoiceAnswer* answer)
	{
		std::lock_guard guard(gate);
		results.push_back(answer->status);
		for (int i = 0; i < answer->fragmentCount; ++i) text += answer->fragments[i].text;
		completed.notify_one();
		return SPEECHBROKERVOICE_OK;
	}
}

int main(int argc, char** argv)
{
	if (argc != 3) return 1;
	WhisperRu::ModelSettings settings;
	settings.id = "whisper-ru-turbo";
	settings.name = "Turbo";
	settings.source = std::filesystem::absolute(argv[1]) / "whisper-ru.json";
	static SpeechBrokerVoiceHost host{};
	host.structBytes = sizeof(host);
	host.abiVersion = SPEECHBROKERVOICE_MODEL_ABI_VERSION;
	host.Register = Register;
	host.Complete = Complete;
	auto* shim = new WhisperRu::ModelShim(settings);
	if (!shim->Register(&host) || callbacks.Start(callbacks.user) != SPEECHBROKERVOICE_OK) return 2;
	std::ifstream input(argv[2], std::ios::binary);
	std::vector<float> pcm;
	float sample;
	while (input.read(reinterpret_cast<char*>(&sample), sizeof(sample))) pcm.push_back(sample);
	SpeechBrokerVoiceRequest request{};
	request.structBytes = sizeof(request);
	request.final = 1;
	request.samples = pcm.data();
	request.sampleCount = static_cast<uint32_t>(pcm.size());
	const char* vocabulary[] = { "Прикрой меня", "Не прикрывай меня" };
	callbacks.SetVocabulary(callbacks.user, vocabulary, 2);
	for (int i = 1; i <= 2; ++i) {
		request.utteranceId = request.turnId = request.serial = i;
		if (callbacks.Submit(callbacks.user, &request) != SPEECHBROKERVOICE_OK) return 3;
	}
	callbacks.Cancel(callbacks.user, 2);
	std::unique_lock guard(gate);
	if (!completed.wait_for(guard, std::chrono::seconds(30), [] { return results.size() >= 2; })) return 4;
	guard.unlock();
	callbacks.Stop(callbacks.user);
	std::cout << text << std::endl;
	return results == std::vector<int>{ SPEECHBROKERVOICE_OK, SPEECHBROKERVOICE_CANCELLED } &&
		text.find("меня") != std::string::npos && !shim->Ready() ? 0 : 5;
}
