// Return normally with the production scheduler and assembly pool started.
// The process must survive static teardown without an SKSE shutdown callback.
#include "Loc.h"
#include "models/ModelHost.h"

#include <cstdio>
#include <cstdlib>
#include <exception>

int main()
{
	std::set_terminate([] {
		std::fputs("terminate while destroying voice workers\n", stderr);
		std::_Exit(27);
	});
	Voice::Loc::Load({}, "english");
	Voice::EarsSettings ears;
	ears.capture.source = Voice::Source::File;
	ears.capture.device.allowDefault = false;
	auto& host = Voice::Models::Host::Get();
	host.Configure({}, ears, {});
	host.SetListening(false);
	if (!host.Begin()) {
		return 1;
	}
	return 0;
}
