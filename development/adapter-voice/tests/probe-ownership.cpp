// Two models owe different startup probes. Only the first answer from the
// intended model may change its standing. No audio device or child is needed.
#include "Loc.h"
#include "models/ModelHost.h"

#include <atomic>
#include <barrier>
#include <chrono>
#include <cstdio>
#include <memory>
#include <string_view>
#include <thread>
#include <vector>

namespace
{
	using Voice::Models::Host;
	using namespace std::chrono_literals;

	struct Stub
	{
		SpeechBrokerVoiceSession session{};
		std::atomic<std::int64_t> probe{ 0 };
		std::atomic<std::int64_t> pass{ 0 };
		bool synchronous{ false };
	};

	std::int32_t Reply(const Stub& sender, std::int64_t id, bool invented);

	std::int32_t SPEECHBROKERVOICE_CALL Start(void*) { return SPEECHBROKERVOICE_OK; }
	void SPEECHBROKERVOICE_CALL Stop(void*) {}

	std::int32_t SPEECHBROKERVOICE_CALL Submit(void* user, const SpeechBrokerVoiceRequest* request)
	{
		auto& model = *static_cast<Stub*>(user);
		if (request->deadlineMs == 0) {
			model.probe.store(request->utteranceId);
		} else {
			if (model.synchronous && Reply(model, request->utteranceId, false) != SPEECHBROKERVOICE_OK) {
				std::fputs("A reply from inside Submit was rejected\n", stderr);
				return SPEECHBROKERVOICE_REFUSED;
			}
			model.pass.store(request->utteranceId);
		}
		return SPEECHBROKERVOICE_OK;
	}

	bool Register(Stub& stub, const char* id)
	{
		SpeechBrokerVoiceModelInfo info{};
		info.structBytes = sizeof(info);
		info.abiVersion = SPEECHBROKERVOICE_MODEL_ABI_VERSION;
		info.id = info.name = id;
		info.language = "ru";
		info.kind = SPEECHBROKERVOICE_KIND_CHILD;
		info.stopMs = 1000;
		info.maxInFlight = 1;
		info.budgetMs = 4000;
		SpeechBrokerVoiceModel model{};
		model.structBytes = sizeof(model);
		model.user = &stub;
		model.Start = Start;
		model.Stop = Stop;
		model.Submit = Submit;
		stub.session.structBytes = sizeof(stub.session);
		return Host::Table()->Register(&info, &model, &stub.session) == SPEECHBROKERVOICE_OK;
	}

	std::int32_t Reply(const Stub& sender, std::int64_t id, bool invented)
	{
		SpeechBrokerVoiceFragment fragment{};
		fragment.text = "Проверка.";
		fragment.endMs = 300;
		fragment.score = 0.8f;
		fragment.endsSentence = 1;
		fragment.lastWordProb = fragment.noSpeechProb = -1.0f;
		fragment.words = fragment.medianGapMs = -1;
		SpeechBrokerVoiceAnswer answer{};
		answer.structBytes = sizeof(answer);
		answer.abiVersion = sender.session.abiVersion;
		answer.utteranceId = id;
		answer.status = SPEECHBROKERVOICE_OK;
		answer.fragmentCount = invented ? 1 : 0;
		answer.fragmentStride = sizeof(fragment);
		answer.fragments = invented ? &fragment : nullptr;
		return Host::Table()->Complete(sender.session.handle, &answer);
	}

	template <class Predicate>
	bool Wait(Predicate ready)
	{
		const auto until = std::chrono::steady_clock::now() + 2s;
		while (!ready()) {
			if (std::chrono::steady_clock::now() >= until) {
				return false;
			}
			std::this_thread::sleep_for(1ms);
		}
		return true;
	}

	bool Check(Stub& a, Stub& b)
	{
		if (!Wait([&] { return a.probe.load() && b.probe.load(); })) {
			return false;
		}
		const auto first = a.probe.load();
		const auto second = b.probe.load();
		if (!first || !second || first == second) {
			std::fputs("Expected two distinct startup requests\n", stderr);
			return false;
		}

		auto& host = Host::Get();
		bool ok = true;
		const auto foreign = Reply(b, first, true);
		if (foreign != SPEECHBROKERVOICE_STALE || host.Find(b.session.handle)->Proven()) {
			std::fputs("A foreign answer qualified the wrong model\n", stderr);
			ok = false;
		}

		std::barrier start(2);
		std::int32_t parallel{};
		std::thread other([&] {
			start.arrive_and_wait();
			parallel = Reply(a, first, true);
		});
		start.arrive_and_wait();
		const auto local = Reply(a, first, true);
		other.join();
		if (!((local == SPEECHBROKERVOICE_OK && parallel == SPEECHBROKERVOICE_STALE) ||
			  (parallel == SPEECHBROKERVOICE_OK && local == SPEECHBROKERVOICE_STALE))) {
			std::fprintf(stderr, "Concurrent answers: %d, %d\n", local, parallel);
			ok = false;
		}
		if (Reply(b, second, false) != SPEECHBROKERVOICE_OK ||
			Reply(b, second, true) != SPEECHBROKERVOICE_STALE) {
			std::fputs("Repeated answer accepted or original probe lost\n", stderr);
			ok = false;
		}

		const auto reports = host.Report();
		for (const auto& r : reports) {
			if (r.silenceProbes != 1 || r.silenceInventions != (r.id == "probe-a" ? 1u : 0u) || r.calls != 0) {
				std::fprintf(stderr, "Unexpected probe statistics for %s\n", r.id.c_str());
				ok = false;
			}
		}
		return ok && reports.size() == 2 && host.Find(a.session.handle)->Proven() &&
		       host.Find(b.session.handle)->Proven();
	}

	bool Pending(Stub& a, Stub& b)
	{
		// A silent file opens a capture epoch. Feed two distinct final
		// passes explicitly, with maxInFlight=1 on each model.
		auto& host = Host::Get();
		host.SetListening(true);
		if (!Wait([&] { return host.Listening()->Numbers().captured > 0; })) {
			return false;
		}
		Voice::Pass pass{};
		pass.audio = std::make_shared<const std::vector<float>>(Voice::kTargetSampleRate, 0.0f);
		pass.anchors = std::make_shared<const std::vector<std::uint32_t>>();
		pass.turnId = 1;
		pass.serial = 1;
		pass.final = true;
		host.OnPass(pass);
		if (!Wait([&] { return a.pass.load() && b.pass.load(); })) {
			return false;
		}
		const auto first = a.pass.load();
		if (b.pass.load() != first) {
			return false;
		}
		++pass.turnId;
		host.OnPass(pass);
		if (!Wait([&] { return b.pass.load() != first; })) {
			return false;
		}
		const auto second = b.pass.load();
		// Only B has received the second request. A is in the roster
		// but still owes the first answer and cannot have received it.
		if (a.pass.load() != first || Reply(a, second, true) != SPEECHBROKERVOICE_STALE) {
			std::fputs("Accepted an answer before Submit\n", stderr);
			return false;
		}
		return Reply(a, first, false) == SPEECHBROKERVOICE_OK &&
		       Wait([&] { return a.pass.load() == second; }) &&
		       Reply(a, second, false) == SPEECHBROKERVOICE_OK &&
		       Reply(a, second, true) == SPEECHBROKERVOICE_STALE &&
		       Wait([&] {
			       const auto reports = host.Report();
			       return reports.size() == 2 && reports[0].calls == 2 && reports[1].calls == 2;
		       });
	}
}

int main(int argc, char** argv)
{
	const bool pending = argc == 4 && std::string_view(argv[3]) == "--silence";
	if (argc != 1 && !pending) {
		return 2;
	}
	Voice::Loc::Load({}, "english");
	Voice::EarsSettings ears;
	ears.capture.source = Voice::Source::File;
	ears.capture.device.allowDefault = false;
	if (pending) {
		ears.capture.file = argv[1];
		ears.capture.fileLoop = false;
		ears.capture.filePaced = false;
	}
	std::atomic<int> published{};
	auto& host = Host::Get();
	host.Configure({}, ears, [&](const Voice::Models::Slice&) { ++published; });
	host.SetListening(false);
	Stub a, b;
	b.synchronous = true;
	const bool ok = Register(a, "probe-a") && Register(b, "probe-b") && host.Begin() &&
	                Check(a, b) && (!pending || Pending(a, b));
	host.SetListening(false);
	for (const auto* stub : { &a, &b }) {
		if (stub->session.handle) {
			Host::Table()->Unregister(stub->session.handle);
		}
	}
	host.JoinWorkers();
	return ok && published == 0 ? 0 : 1;
}
