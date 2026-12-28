// Exercise pitch windows without a game, audio endpoint or model.
#include "turn/Prosody.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <fcntl.h>
#include <io.h>
#include <string_view>
#include <vector>

namespace
{
	// Hold the range constant. The live estimator keeps a streaming
	// histogram while Audiolab can compute percentiles from the whole WAV.
	constexpr Voice::PitchSpan span{ 100.0f, 300.0f, 8 };

	bool Boundaries(Voice::PitchTracker& tracker)
	{
		std::vector<float> tone(1601);
		for (std::size_t i = 0; i < tone.size(); ++i) {
			tone[i] = i % 80 < 40 ? 0.125f : -0.125f;  // 200 Hz
		}
		std::vector<float> hz;
		for (const std::size_t n : { 639U, 640U, 641U, 959U, 960U, 1600U, 1601U }) {
			const auto input = std::span<const float>{ tone }.first(n);
			const auto count = n < 640 ? 0 : 1 + (n - 640) / 320;
			hz.clear();
			if (tracker.Track(input, hz) != count || hz.size() != count ||
				!std::ranges::all_of(hz, [](float value) { return value == 200.0f; })) {
				std::fprintf(stderr, "Unexpected pitch at %zu samples\n", n);
				return false;
			}
			const auto fall = Voice::TerminalFall(tracker, input, span);
			if (n <= 1600 ? fall.has_value() : fall != 0.5f) {
				std::fprintf(stderr, "Unexpected terminal fall at %zu samples\n", n);
				return false;
			}
		}
		return true;
	}

	int Measure(Voice::PitchTracker& tracker)
	{
		// The comparison test supplies a count followed by 16 kHz mono
		// float32 samples on a local pipe. Do not persist the signal.
		std::uint32_t count{};
		if (_setmode(_fileno(stdin), _O_BINARY) == -1 ||
			std::fread(&count, sizeof(count), 1, stdin) != 1 || count > 120U * Voice::kTargetSampleRate) {
			return 2;
		}
		std::vector<float> pcm(count);
		if (std::fread(pcm.data(), sizeof(float), count, stdin) != count ||
			std::fgetc(stdin) != EOF || std::ferror(stdin) ||
			!std::ranges::all_of(pcm, [](float value) { return std::isfinite(value); })) {
			return 2;
		}
		std::vector<float> hz;
		tracker.Track(pcm, hz);
		const auto fall = Voice::TerminalFall(tracker, pcm, span);
		std::printf("%.9g", static_cast<double>(fall.value_or(-1.0f)));
		for (const auto value : hz) {
			std::printf(" %.9g", static_cast<double>(value));
		}
		std::putchar('\n');
		return std::ferror(stdout) ? 1 : 0;
	}
}

int main(int argc, char** argv)
{
	Voice::PitchTracker tracker{ Voice::ProsodySettings{} };
	tracker.Prepare();
	if (argc == 1) {
		return Boundaries(tracker) ? 0 : 1;
	}
	return argc == 2 && std::string_view(argv[1]) == "--track" ? Measure(tracker) : 2;
}
