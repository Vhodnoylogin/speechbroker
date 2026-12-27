// A new earlier deadline must interrupt the scheduler's wait for an older one.
#include "models/ModelHost.h"

#include <chrono>
#include <cstdio>
#include <memory>
#include <semaphore>
#include <thread>
#include <vector>

int main()
{
	using namespace std::chrono_literals;
	using namespace Voice::Models;
	std::binary_semaphore started{ 0 }, closed{ 0 };
	Scheduler timer;
	const auto make = [](std::int64_t id, Clock::time_point deadline) {
		return std::make_shared<Collector>(id, Voice::Pass{}, std::vector<SpeechBrokerVoiceHandle>{ 1 }, deadline);
	};
	const auto first = make(1, Clock::now());
	const auto later = make(2, Clock::now() + 5s);
	timer.Arm(*later->Deadline(), later);
	timer.Arm(*first->Deadline(), first);
	timer.Begin(65536, [&](const std::shared_ptr<Collector>& item) {
		if (item == first) {
			started.release();
		} else {
			closed.release();
		}
	});
	if (!started.try_acquire_for(2s)) {
		timer.End();
		return 1;
	}
	// Give the worker time to start waiting on the five-second deadline.
	std::this_thread::sleep_for(40ms);
	const auto earlier = make(3, Clock::now() + 60ms);
	timer.Arm(*earlier->Deadline(), earlier);
	const bool fired = closed.try_acquire_for(1s);
	const auto now = Clock::now();
	timer.End();
	if (!fired || now < *earlier->Deadline() || earlier->Close() || !later->Close()) {
		std::fputs("Earlier collector deadline was not respected\n", stderr);
		return 2;
	}
	return 0;
}
