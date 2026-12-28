#include "models/Reputation.h"

#include <cstdio>

int main()
{
	using namespace Voice::Models;
	int errors = 0;
	const auto check = [&](bool passed, const char* name) {
		if (!passed) {
			std::fprintf(stderr, "Solo final: %s\n", name);
			++errors;
		}
	};

	ReputationSettings settings;
	Reputation model("cpu", settings);
	model.Declare(Speed::Fast, 8000);
	for (const auto value : { 3103, 1803, 2321, 1021 }) {
		model.NoteCall(value, {});
	}
	check(model.MeasuredClass() == Speed::Fast, "early class");
	check(model.DeadlineMs(2000, 1000, true) == 9000, "shortened bootstrap");
	model.NoteCall(2322, {});
	model.NoteCall(1022, {});
	check(model.MeasuredClass() == Speed::Accurate, "did not leave interim roster");
	check(model.DeadlineMs(2000, 1000, false) == 3103, "changed shared or interim budget");
	check(model.DeadlineMs(2000, 1000, true) == 4103, "no reserve for independent final");
	check(model.Latency(0.9) == 3103, "reserve was stored as a measurement");
	check(model.DeadlineMs(2000, 0, true) == 3103, "ignored zero slack");
	check(model.DeadlineMs(2000, -100, true) == 3103, "negative reserve");
	model.Declare(Speed::Fast, 3200);
	check(model.DeadlineMs(2000, 1000, true) == 3200, "exceeded declared headroom");
	model.Declare(Speed::Fast, 0);
	check(model.DeadlineMs(3500, 1000, true) == 3500, "ignored default budget");
	check(model.DeadlineMs(2000, 1000, true) == 3103, "reduced measured budget");

	Reputation fast("fast", settings);
	fast.Declare(Speed::Accurate, 8000);
	for (int i = 0; i < settings.latencySamplesNeeded; ++i) {
		fast.NoteCall(settings.fastBelowMs, {});
	}
	check(fast.MeasuredClass() == Speed::Fast, "measured fast class");
	check(fast.DeadlineMs(2000, 1000, true) == settings.fastBelowMs, "reserve on fast path");
	return errors == 0 ? 0 : 1;
}
