// Exercise the production parser only. This test never starts the capture pump.
#include "Config.h"
#include "Loc.h"

#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string_view>

int main()
{
	using namespace Voice;
	if (std::filesystem::current_path().filename() != "config-test") {
		std::fputs("Run voice-config-source from its CTest scratch directory.\n", stderr);
		return 2;
	}
	Loc::Load({}, "english");
	const auto home = std::filesystem::path{ "Data/SKSE/Plugins/speechbroker/adapters/voice" };
	std::filesystem::create_directories(home);
	const auto input = home / "speechbroker-voice.json";
	const auto load = [&](std::string_view capture) {
		{
			std::ofstream file(input);
			file << R"({"ears":{"capture":)" << capture << "}}";
			if (!file) {
				std::exit(2);
			}
		}
		return Config::Load();
	};
	if (!load(R"({"source":"file","file":"answer.wav","filePaced":true})") ||
		Config::Get().ears.capture.source != Source::File || !Config::Get().ears.capture.filePaced) {
		return 1;
	}
	for (const auto* bad : {
			R"({"source":"fiel","file":"answer.wav"})", R"({"source":""})",
			R"({"source":"device "})", R"({"source":false})", R"({"file":"answer.wav"})",
			R"({"source":"file"})", R"({"source":"file","file":"../outside.wav"})",
			R"({"source":"file","file":"bad\u0000file.wav"})", R"({"source":"file","file":"C:/answer.wav"})" }) {
		if (load(bad) || Config::Get().ears.capture.source != Source::File ||
			!Config::Get().ears.capture.filePaced) {
			std::fprintf(stderr, "Invalid capture settings accepted or partially applied: %s\n", bad);
			return 1;
		}
	}
	if (!load(R"({"source":"device"})") || Config::Get().ears.capture.source != Source::Device ||
		Config::Get().ears.capture.filePaced || !load("{}") || Config::Get().ears.capture.source != Source::Device) {
		return 1;
	}
	std::puts("PASS explicit file and device, legacy defaults, rejected invalid sources and paths");
}
