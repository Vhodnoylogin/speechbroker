// Drive the native capture path twice. This executable only accepts a file.
#include "Loc.h"
#include "turn/Ears.h"

#include <chrono>
#include <cstdio>
#include <semaphore>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

int main(int argc, char** argv)
{
	using namespace std::chrono_literals;
	const bool silence = argc == 4 && std::string_view(argv[3]) == "--silence";
	const bool twice = argc == 4 && std::string_view(argv[3]) == "--twice";
	if (argc != 3 && !silence && !twice) {
		return 2;
	}
	const std::size_t expected = silence ? 0 : twice ? 2 : 1;
	Voice::Loc::Load({}, "english");
	Voice::EarsSettings settings;
	settings.capture.source = Voice::Source::File;
	settings.capture.file = argv[1];
	settings.capture.filePaced = false;
	settings.capture.fileLoop = false;
	// The unpaced producer can fill the ring before the consumer starts.
	settings.capture.ringMs = 32000;
	const auto frames = std::stoull(argv[2]);
	Voice::Ears ears(settings);
	for (int run = 1; run <= 2; ++run) {
		std::binary_semaphore done(0);
		const auto first = ears.NextTurnId();
		std::vector<Voice::Pass> finals;
		ears.OnPass([&](const Voice::Pass& pass) {
			if (pass.final) {
				finals.push_back(pass);
				if (finals.size() == expected) {
					done.release();
				}
			}
		});
		const auto before = ears.Numbers();
		if (!ears.Start()) {
			return 3;
		}
		const auto ready = silence || done.try_acquire_for(3s);
		const auto until = std::chrono::steady_clock::now() + 3s;
		while (ears.Numbers().captured - before.captured < frames && std::chrono::steady_clock::now() < until) {
			std::this_thread::sleep_for(1ms);
		}
		ears.Stop();
		const auto counts = ears.Numbers();
		std::printf("run %d, samples %llu/%llu, final passes %zu\n", run,
			static_cast<unsigned long long>(counts.captured - before.captured), frames, finals.size());
		if (!ready || counts.captured - before.captured != frames || counts.lost != 0 || counts.trigger <= 0) {
			return 4;
		}
		if (counts.turns - before.turns != expected || finals.size() != expected ||
			(silence && (counts.passes || counts.floor != 0))) {
			return 5;
		}
		auto next = first;
		for (const auto& pass : finals) {
			if (pass.turnId != next++ || pass.lostSamples || pass.SampleCount() == 0) {
				return 6;
			}
		}
	}
	return 0;
}
