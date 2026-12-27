#pragma once

#include <SKSE/SKSE.h>

// Both SDK families target x64. SKSEVR still uses SKSEPlugin_Query.
namespace SpeechBrokerBuild
{
	template <class Data = SKSE::PluginVersionData>
	constexpr Data Version()
	{
		Data v;
		v.PluginVersion(REL::Version{ 0, 1, 0 });
		v.PluginName(PLUGIN_NAME);
		v.AuthorName(PLUGIN_AUTHOR);
		if constexpr (requires { v.UsesUpdatedStructs(); }) {
			// Keep the SDK's Address Library V5 flag and declare the post-629 layout.
			v.UsesAddressLibrary();
			v.UsesUpdatedStructs();
		} else {
			v.UsesAddressLibrary(true);
			v.UsesStructsPost629(true);
		}
		v.CompatibleVersions({ SKSE::RUNTIME_SSE_LATEST });
		return v;
	}
}
