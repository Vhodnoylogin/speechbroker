// Exercise the two native cores and the real CPU child, without SKSE or devices.
#include "Loc.h"
#include "ModelShim.h"
#include "models/ModelHost.h"

#include <chrono>
#include <cstdio>
#include <filesystem>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

namespace
{
	using namespace std::chrono_literals;
	using Clock = std::chrono::steady_clock;
	namespace fs = std::filesystem;
	SpeechBrokerVoiceHandle handle{};

	// A capture pass and a request accepted by a model are different.
	// After five measured calls the CPU model can leave the interim
	// roster. Check final submissions individually, without storing PCM.
	struct Pass
	{
		std::int64_t turn;
		std::int32_t serial;
		bool final;
	};
	SpeechBrokerVoiceModel observed{};
	decltype(observed.Submit) submit{};
	std::mutex passLock;
	std::vector<Pass> accepted;
	bool tracking{ false };

	std::int32_t SPEECHBROKERVOICE_CALL Observe(void* user, const SpeechBrokerVoiceRequest* request)
	{
		const auto result = submit(user, request);
		const std::lock_guard lock(passLock);
		if (tracking && result == SPEECHBROKERVOICE_OK) {
			accepted.push_back({ request->turnId, request->serial, request->final == 1 });
		}
		return result;
	}

	bool AllPasses(const Voice::Models::Reputation::Numbers& report, std::size_t turns, bool turbo)
	{
		const std::lock_guard lock(passLock);
		if (report.calls != accepted.size()) {
			return false;
		}
		// Turbo starts on the accurate roster. With at most four turns the
		// replay cannot reach the five calls needed to reclassify it.
		if (turbo && (accepted.size() != turns || report.measuredClass != Voice::Models::Speed::Accurate)) {
			return false;
		}
		std::size_t at = 0;
		for (std::size_t i = 1; i <= turns; ++i) {
			const auto turn = static_cast<std::int64_t>(i);
			if (at < accepted.size() && !accepted[at].final) {
				if (accepted[at].turn != turn || accepted[at].serial != 1) {
					return false;
				}
				++at;
			} else if (!turbo && (i != 4 || report.measuredClass != Voice::Models::Speed::Accurate)) {
				return false;
			}
			if (at >= accepted.size() || !accepted[at].final || accepted[at].turn != turn ||
			    accepted[at].serial != 2) {
				return false;
			}
			++at;
		}
		return at == accepted.size();
	}

	std::int32_t SPEECHBROKERVOICE_CALL Register(const SpeechBrokerVoiceModelInfo* info,
		const SpeechBrokerVoiceModel* model, SpeechBrokerVoiceSession* session)
	{
		observed = *model;
		submit = model->Submit;
		observed.Submit = Observe;
		const auto result = Voice::Models::Host::Table()->Register(info, &observed, session);
		handle = session->handle;
		return result;
	}

	struct Session
	{
		Voice::Models::Host& host;
		~Session()
		{
			host.SetListening(false);
			host.Unregister(handle);
			host.JoinWorkers();
		}
	};

	struct Results
	{
		std::mutex lock;
		std::vector<Voice::Models::Slice> slices;
	};
}

int main(int argc, char** argv)
{
	const bool turbo = argc > 7 && std::string_view(argv[7]) == "--turbo";
	int next = turbo ? 8 : 7;
	const bool automatic = argc > next && std::string_view(argv[next]) == "--auto-threads";
	if (automatic) {
		++next;
	}
	const std::string_view mode = argc == next + 1 ? argv[next] : "";
	const bool paired = mode == "--paired-negation";
	const bool negative = mode == "--negation" || paired;
	const bool radio = mode == "--radio" || negative;
	if (argc != next && !radio && mode != "--twice") {
		std::fputs("Usage: voice-whisper-replay ROOT CHILD LIBRARY WEIGHTS WAV BUDGET_MS "
			"[--turbo] [--auto-threads] [--twice|--radio|--negation|--paired-negation]\n",
			stderr);
		return 2;
	}
	const std::size_t expected = paired ? 4 : negative ? 3 : argc == next + 1 ? 2 : 1;
	const auto root = fs::canonical(argv[1]);
	const auto relative = [&](const fs::path& path) {
		const auto rel = fs::canonical(path).lexically_relative(root);
		if (rel.empty() || *rel.begin() == "..") {
			throw std::runtime_error("Use files inside the selected test root");
		}
		return rel.string();
	};
	WhisperRu::ModelSettings model;
	model.id = turbo ? "whisper-ru-turbo" : "whisper-ru-small";
	model.name = turbo ? "Whisper large-v3-turbo, Russian" : "Whisper small, Russian";
	model.declaredClass = turbo ? "accurate" : "fast";
	model.budgetMs = std::stoi(argv[6]);
	if (model.budgetMs < 1 || model.budgetMs > 30000) {
		return 2;
	}
	model.source = root / (turbo ? "whisper-ru.json" : "whisper-ru-small.json");
	model.child.exec = relative(argv[2]);
	model.child.library = relative(argv[3]);
	model.weightsRelative = relative(argv[4]);
	model.child.device = "cpu";
	model.child.threads = automatic ? 0 : 4;
	model.requireSums = true;

	Voice::Loc::Load({}, "english");
	Voice::EarsSettings ears;
	ears.capture.source = Voice::Source::File;
	const auto wav = fs::canonical(argv[5]).lexically_relative(fs::current_path());
	if (wav.empty() || *wav.begin() == ".." || !fs::is_regular_file(wav)) {
		std::fputs("Place the test WAV under the working directory\n", stderr);
		return 2;
	}
	ears.capture.file = wav.string();
	ears.capture.fileLoop = false;
	ears.capture.filePaced = true;
	ears.capture.device.allowDefault = false;
	auto results = std::make_shared<Results>();
	auto& host = Voice::Models::Host::Get();
	host.Configure({}, ears, [results](const Voice::Models::Slice& piece) {
		const std::lock_guard lock(results->lock);
		results->slices.push_back(piece);
	});
	static auto table = *Voice::Models::Host::Table();
	table.Register = Register;
	auto* shim = new WhisperRu::ModelShim(model);  // model callbacks have process lifetime
	if (!shim->Register(&table) || !handle || !host.Begin()) {
		return 3;
	}
	const Session session{ host };
	const auto start = Clock::now();
	for (;;) {
		const auto reports = host.Report();
		if (reports.size() == 1 && reports.front().silenceProbes == 1) {
			break;
		}
		if (Clock::now() - start > 45s) {
			std::fputs("Model did not complete startup and probe\n", stderr);
			return 4;
		}
		std::this_thread::sleep_for(20ms);
	}

	host.SetVocabulary({ "закрой дверь", "проверка связи", "что вокруг" });
	{
		const std::lock_guard lock(results->lock);
		if (!results->slices.empty() || host.Report().front().calls != 0) {
			std::fputs("Startup silence entered the speech path\n", stderr);
			return 7;
		}
	}
	{
		const std::lock_guard lock(passLock);
		tracking = true;
	}
	host.SetListening(true);
	// game_check.py writes mono PCM16 at 16 kHz with a 44-byte WAV header.
	// Permit long pre-rolls and wait for both the statistics and the actual
	// publication. They are updated at different stages of assembly.
	const auto bytes = fs::file_size(wav);
	const auto duration = std::chrono::seconds(bytes / 32000);
	const auto until = Clock::now() + duration + 30s;
	while (Clock::now() < until) {
		const auto report = host.Report().front();
		if (report.failures || report.timeouts || report.dropped) {
			break;
		}
		if (AllPasses(report, expected, turbo) && host.Listening()->Numbers().captured * 2 + 44 >= bytes) {
			const std::lock_guard lock(results->lock);
			if (results->slices.size() >= expected) {
				break;
			}
		}
		std::this_thread::sleep_for(20ms);
	}
	const auto capture = host.Listening()->Numbers();
	const auto report = host.Report().front();
	const std::lock_guard lock(results->lock);
	std::printf("calls=%llu timeouts=%llu dropped=%llu p50=%d p90=%d probeText=%llu pieces=%zu\n",
		report.calls, report.timeouts, report.dropped, report.latencyP50, report.latencyP90,
		report.silenceInventions, results->slices.size());
	std::printf("passes=%llu finalOnlyAfterMeasurement=%d finalOnlyAtStart=%d\n",
		static_cast<unsigned long long>(capture.passes), !turbo && report.measuredClass == Voice::Models::Speed::Accurate,
		turbo);
	std::printf("model=%s threads=%d budgetMs=%d captured=%llu lost=%llu turns=%llu failures=%llu\n",
		model.id.c_str(), model.child.threads, model.budgetMs, capture.captured, capture.lost, capture.turns,
		report.failures);
	if (!AllPasses(report, expected, turbo) || report.failures || report.timeouts || report.dropped ||
		capture.turns != expected || capture.lost || capture.passes != 2 * expected ||
		capture.captured * 2 + 44 != bytes || results->slices.size() != expected) {
		return 1;
	}
	std::int32_t previous = 0;
	for (std::size_t i = 0; i < results->slices.size(); ++i) {
		const auto& slice = results->slices[i];
		if (slice.id <= previous || slice.refines || !slice.supersedes.empty() || slice.hypotheses.empty()) {
			return 5;
		}
		previous = slice.id;
		const auto& best = slice.hypotheses.front();
		std::printf("piece=%d refines=%d model=%s latencyMs=%d score=%.3f complete=%.3f text=%s\n",
			slice.id, slice.refines, best.model.c_str(), best.latencyMs, best.score, slice.complete, best.text.c_str());
		if (best.latencyMs <= 0 || best.model != model.id) {
			return 6;
		}
		const auto key = best.Key();
		if (paired && i == 1) {
			constexpr std::string_view prefix = "дверьми не ";
			if (!key.starts_with(prefix)) {
				return 6;
			}
			const auto verb = std::string_view(key).substr(prefix.size());
			if (verb.empty() || verb == "не" || verb == "нет" || verb.find(' ') != verb.npos) {
				return 6;
			}
			std::printf("recordedMarker=preserved exactVerb=%d\n", verb == "хлопай");
			if (turbo && verb != "хлопай") {
				return 6;
			}
			continue;
		}
		const auto* phrase = negative && i + 2 == expected ? "не закрывай дверь" :
		                     radio && i + 1 == expected ? "проверка связи" : "закрой дверь";
		if (key != phrase) {
			return 6;
		}
	}
	return 0;
}
