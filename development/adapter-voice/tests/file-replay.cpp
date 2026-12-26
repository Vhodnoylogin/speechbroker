// Drive the native capture path twice. This executable only accepts a file.
#include "Loc.h"
#include "turn/Ears.h"

#include <chrono>
#include <cstdio>
#include <semaphore>
#include <string>
#include <vector>

int main(int argc, char** argv)
{
	using namespace std::chrono_literals;
	if (argc != 3) {
		return 2;
	}
	Voice::Loc::Load({}, "english");
	Voice::EarsSettings settings;
	settings.capture.source = Voice::Source::File;
	settings.capture.file = argv[1];
	settings.capture.filePaced = false;
	settings.capture.fileLoop = false;
	const auto frames = std::stoull(argv[2]);
	Voice::Ears ears(settings);
	for (int run = 1; run <= 2; ++run) {
		std::binary_semaphore done(0);
		const auto first = ears.NextTurnId();
		std::vector<Voice::Pass> finals;
		ears.OnPass([&](const Voice::Pass& pass) {
			if (pass.final) {
				finals.push_back(pass);
				if (finals.size() == 1) {
					done.release();
				}
			}
		});
		const auto before = ears.Numbers().captured;
		if (!ears.Start()) {
			return 3;
		}
		const auto ready = done.try_acquire_for(3s);
		const auto until = std::chrono::steady_clock::now() + 1s;
		while (ears.Numbers().captured - before < frames && std::chrono::steady_clock::now() < until) {
			std::this_thread::sleep_for(1ms);
		}
		ears.Stop();
		const auto counts = ears.Numbers();
		std::printf("run %d, samples %llu/%llu, final passes %zu\n", run,
			static_cast<unsigned long long>(counts.captured - before), frames, finals.size());
		if (!ready || counts.captured - before != frames || counts.lost != 0 || finals.size() != 1 ||
			finals.front().turnId != first || finals.front().lostSamples || finals.front().SampleCount() == 0) {
			return 4;
		}
	}
	return 0;
}
