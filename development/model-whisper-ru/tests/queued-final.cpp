#include "QueuedInterim.h"

#include <cstdio>
#include <limits>

int main()
{
	using namespace WhisperRu;
	int errors = 0;
	const auto check = [&](bool ok, const char* reason) {
		if (!ok) {
			std::fprintf(stderr, "Queued final: %s\n", reason);
			++errors;
		}
	};

	Wire::Request input;
	input.turnId = 8;
	input.utteranceId = 17;
	input.serial = 1;
	input.samples = { 0.0f, 0.5f, -0.25f, 0.0f };
	Wire::Reply output;
	output.status = Wire::kStatusOk;
	output.utteranceId = 17;
	output.serial = 1;
	output.fragments.emplace_back().text = "Не закрывай дверь.";
	using Child::QueuedInterim;
	check(QueuedInterim::Eligible(input, output), "complete interim");

	auto finalPass = input;
	finalPass.final = 1;
	finalPass.utteranceId = 18;
	finalPass.serial = 2;
	finalPass.deadlineMs = 1234;
	const QueuedInterim prior{ input, output };
	check(prior.Matches(finalPass), "same audio and same turn");

	const auto mismatch = [&](auto change) {
		auto copy = finalPass;
		change(copy);
		return !prior.Matches(copy);
	};
	check(mismatch([](auto& r) { r.samples.back() = .001f; }), "changed last sample");
	check(mismatch([](auto& r) { r.samples[2] = -.255f; }), "changed middle sample");
	check(mismatch([](auto& r) { r.samples.front() = -0.f; }), "different bytes");
	check(mismatch([](auto& r) { r.samples.pop_back(); }), "shorter buffer");
	check(mismatch([](auto& r) { r.samples.push_back(0.f); }), "longer buffer");
	check(mismatch([](auto& r) { r.final = 0; }), "another interim");
	check(mismatch([](auto& r) { ++r.turnId; }), "another turn");
	check(mismatch([](auto& r) { --r.utteranceId; }), "old request");
	check(mismatch([](auto& r) { r.serial = std::numeric_limits<std::int32_t>::min(); }), "bad serial");
	check(mismatch([](auto& r) { ++r.serial; }), "missing pass");
	check(mismatch([](auto& r) { ++r.lostSamples; }), "gap on final");
	const auto reject = [&](auto change) {
		auto request = input;
		auto reply = output;
		change(request, reply);
		return !QueuedInterim::Eligible(request, reply);
	};
	check(reject([](auto& r, auto&) { r.final = 1; }), "no repeat after final");
	check(reject([](auto& r, auto&) { r.lostSamples = 1; }), "gap on interim");
	check(reject([](auto& r, auto&) { r.samples.clear(); }), "empty request");
	check(reject([](auto&, auto& a) { a.status = Wire::kStatusFailed; }), "failed response");
	check(reject([](auto&, auto& a) { a.lostSamples = 1; }), "lost input");
	check(reject([](auto&, auto& a) { a.failed = "incomplete"; }), "error text");
	check(reject([](auto&, auto& a) { ++a.serial; }), "wrong response serial");
	check(reject([](auto&, auto& a) { a.fragments.clear(); }), "empty response");
	return errors == 0 ? 0 : 1;
}
