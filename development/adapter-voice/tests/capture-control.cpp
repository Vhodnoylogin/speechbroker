#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include "audio/AudioLease.h"
#include "turn/CaptureControl.h"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <semaphore>
#include <string_view>
#include <thread>

namespace
{
	using namespace std::chrono_literals;

	void Check(bool ok, const char* name)
	{
		if (!ok) {
			std::fprintf(stderr, "FAIL %s\n", name);
			std::exit(1);
		}
	}

	struct FakeSource
	{
		std::int64_t next{ 1 };
		std::atomic_int starts{}, stops{};
		std::binary_semaphore started{ 0 }, release{ 0 }, stopped{ 0 };

		std::int64_t NextTurnId() const { return next; }
		bool Start()
		{
			++starts;
			++next;
			started.release();
			Check(release.try_acquire_for(2s), "Start timeout");
			return true;
		}
		void Stop()
		{
			++stops;
			stopped.release();
		}
	};

	void Switching()
	{
		FakeSource source;
		{
			Voice::CaptureControl control;
			Check(!control.CanPublish(1), "initial reserve");
			control.Request(true);  // bridge message before DataLoaded
			control.Attach(source);
			Check(source.started.try_acquire_for(2s), "initial start");
			control.Request(true);
			control.Request(false);  // while Start is still opening
			Check(!control.CanPublish(1), "withdrawal must be immediate");
			control.Request(true);  // coalesced off-on must discard the old turn
			source.release.release();
			Check(source.stopped.try_acquire_for(2s), "withdrawn start not closed");
			Check(source.started.try_acquire_for(2s), "reactivation");
			Check(!control.CanPublish(1) && control.CanPublish(2), "stale result crossed activation");
			source.release.release();
			control.Request(false);
			Check(source.stopped.try_acquire_for(2s), "deactivation");
			Check(!control.CanPublish(2), "reserve publication");
			control.Request(true);
			Check(source.started.try_acquire_for(2s), "last activation");
			source.release.release();
			control.End();
			Check(source.stopped.try_acquire(), "final stop ran after the owner returned");
			Check(!control.CanPublish(3), "publication during shutdown");
			control.End();
		}
		Check(source.starts == 3 && source.stops == 3, "unbalanced device lifetime");
	}

	void Reserve()
	{
		FakeSource source;
		{
			Voice::CaptureControl control;
			control.Request(true);
			control.Request(false);
			control.Attach(source);
			control.Request(false);
		}
		Check(source.starts == 0 && source.stops == 0, "reserved microphone was opened");
	}
}

int main(int argc, char** argv)
{
	// Interoperability probe. Never opens any actual audio device.
	if (argc == 2 && std::string_view(argv[1]) == "--probe-lease") {
		return Voice::AudioLease{} ? 0 : 3;
	}
	if (argc == 2 && std::string_view(argv[1]) == "--hold-lease") {
		// The test parent keeps its pipe open only during the competing
		// request. EOF also releases the lease if the parent disappears.
		if (GetFileType(GetStdHandle(STD_INPUT_HANDLE)) != FILE_TYPE_PIPE) {
			return 2;
		}
		Voice::AudioLease lease;
		if (!lease) {
			return 3;
		}
		std::puts("ready");
		std::fflush(stdout);
		return std::getc(stdin) == EOF ? 0 : 2;
	}
	Reserve();
	Switching();
	std::puts("PASS reserve, reactivation, outstanding pass, close");
}
