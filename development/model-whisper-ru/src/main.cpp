// The SKSE half of the model mod, and deliberately the thin one.
//
// Everything that is hard - the debt of exactly one Complete, the queue that
// must never wait, the recognition thread, the sentinels - is in
// src/core, which contains no RE/ and no SKSE/ and can be exercised without a
// game. What is left here is the plumbing that only SKSE can do: the three entry
// points, the log directory, the language the game runs in, and catching one
// broadcast.
//
// THE HANDSHAKE, WHICH IS FOUR FACTS AND NOT ONE OF THEM IS GUESSABLE. The
// adapter broadcasts SPEECHBROKERVOICE_MESSAGE_HOST under its own plugin name at
// kDataLoaded. THE PAYLOAD IS A POINTER TO THE POINTER - dataLen is
// sizeof(void*) and the table is reached by dereferencing once - which is the
// house convention and not a slip. And THERE IS NO SECOND BROADCAST: a model
// that was not listening is simply never registered, never asked for anything,
// and recognition carries on with whatever else is installed.
//
// WHERE THE LISTENER GOES UP, AND WHY NOT IN SKSEPlugin_Load. SKSE resolves the
// sender's NAME into a handle at the moment RegisterListener is called, and it
// refuses the call outright when that plugin is not loaded yet - PluginManager.cpp
// does LookupHandleFromName, gets kPluginHandle_Invalid and returns false, having
// already written "registering plugin listener" to its log. Plugins are loaded in
// the alphabetical order of their file names, so SpeechBrokerModelWhisperRu.dll
// goes up a step BEFORE SpeechBrokerVoiceAdapter.dll: from inside SKSEPlugin_Load
// the adapter does not exist. kPostLoad is the first moment at which every plugin
// is certainly loaded, and it is still far ahead of the broadcast at kDataLoaded.
// Measured on 20.09.2026: SKSE logged the registration, the adapter logged the
// broadcast, the handshake line never appeared - the refusal had been dropped
// together with the return value, so the whole mod sat there registering nothing.

#include <RE/Skyrim.h>
#include <SKSE/SKSE.h>
#include "../../skse/PluginVersion.h"

#include "speechbroker-voice-model.h"


#include "core/Log.h"
#include "core/ModelShim.h"
#include "core/Settings.h"

#include <string>
#include <cstring>
#include <nlohmann/json.hpp>
#include <objbase.h>

namespace
{
	using namespace WhisperRu;
	std::atomic_bool modelsPublished{ false };

	std::filesystem::path ThisModuleFolder()
	{
		HMODULE self = nullptr;
		if (!::GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS |
				GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
				reinterpret_cast<LPCWSTR>(&ThisModuleFolder), &self)) {
			return {};
		}
		std::wstring path(MAX_PATH, L'\0');
		for (;;) {
			const DWORD got = ::GetModuleFileNameW(self, path.data(), static_cast<DWORD>(path.size()));
			if (got == 0) {
				return {};
			}
			if (got < path.size()) {
				path.resize(got);
				break;
			}
			// A path longer than MAX_PATH is not exotic under MO2, whose virtual
			// tree adds a prefix of its own to everything.
			path.resize(path.size() * 2);
		}
		return std::filesystem::path(path).parent_path();
	}



	// Where this mod keeps its own things, relative to the folder the DLL was
	// loaded from - which is Data\SKSE\Plugins. It is not a setting and cannot
	// be one: it is the path the settings file itself is found at, and a
	// setting that says where the settings are is a joke with a long tail. It is
	// not an absolute path either; the folder of the DLL is asked of the loader.
	constexpr auto kOwnFolder = L"speechbroker/models/whisper-ru";
	constexpr auto kLocalizationFolder = L"localization";
	constexpr auto kTableName = "speechbrokermodelwhisperru";

	// Which language to render OUR OWN log in. "auto" is the language the game
	// runs in. Asking the engine rather than reading Skyrim.ini ourselves
	// matters: which of the several ini files wins is decided by the launcher,
	// by MO2 and by whichever the player last edited, and the engine has settled
	// all of that by the time we ask.
	std::string ResolveLanguage(const std::string& a_asked)
	{
		if (!a_asked.empty() && a_asked != "auto") {
			return a_asked;
		}
		if (auto* ini = RE::INISettingCollection::GetSingleton()) {
			if (auto* setting = ini->GetSetting("sLanguage:General")) {
				if (setting->GetType() == RE::Setting::Type::kString) {
					if (const auto* value = setting->GetString(); value && *value) {
						return value;
					}
				}
			}
		}
		return "english";
	}

	void OnMessage(SKSE::MessagingInterface::Message* a_message)
	{
		if (!a_message || a_message->type != SPEECHBROKERVOICE_MESSAGE_HOST) {
			return;
		}
		// Refuse the message if dataLen is not sizeof(void*). The contract says
		// so in as many words, and the reason is that the alternative is
		// dereferencing whatever a future sender put there.
		if (a_message->dataLen != sizeof(void*)) {
			Log::Error("$SBWHISPERRU_LOG_HOST_PAYLOAD", static_cast<std::uint32_t>(a_message->dataLen));
			return;
		}
		const auto* host = *static_cast<const SpeechBrokerVoiceHost**>(a_message->data);
		if (!host) {
			return;
		}

		// Register is the ONE call a shim makes from its SKSE message handler,
		// and it is deliberately trivial. Nothing here brings a model up: Start
		// comes later, on a worker of the adapter's, and a model whose kind the
		// player has forbidden is refused before Start is ever reached - so a
		// forbidden model must not have started a process by now.
		int registered = 0;
		for (auto* model : Models()) {
			if (!model->Enabled()) {
				Log::Info("$SBWHISPERRU_LOG_MODEL_OFF", model->Id());
				continue;
			}
			if (model->Register(host)) {
				++registered;
			}
		}
		Log::Info("$SBWHISPERRU_LOG_HANDSHAKE", static_cast<std::int32_t>(registered),
			static_cast<std::int32_t>(Models().size()), host->abiVersion);
	}

	// The name of the adapter's plugin, which is the address the broadcast comes
	// from. A shim for another adapter changes this line and nothing else.
	constexpr const char* kAdapterPluginName = "SpeechBrokerVoiceAdapter";

	// SKSE's own messages, and only one of them matters: at kPostLoad every
	// plugin is loaded, so the adapter's name can finally be resolved. Whether it
	// resolved is written down either way - a silent refusal here means a mod that
	// loads, reads its settings, reports its models and then does nothing at all.
	void OnSkseMessage(SKSE::MessagingInterface::Message* a_message)
	{
		if (!a_message || a_message->type != SKSE::MessagingInterface::kPostLoad) {
			return;
		}
		auto* messaging = SKSE::GetMessagingInterface();
		if (messaging && messaging->RegisterListener(kAdapterPluginName, OnMessage)) {
			Log::Info("$SBWHISPERRU_LOG_LISTENER_UP", kAdapterPluginName);
		} else {
			Log::Error("$SBWHISPERRU_LOG_LISTENER_REFUSED", kAdapterPluginName);
		}
	}
}

extern "C" __declspec(dllexport) bool SKSEPlugin_Query(const SKSE::QueryInterface* a_skse,
	SKSE::PluginInfo* a_info)
{
	a_info->infoVersion = SKSE::PluginInfo::kVersion;
	a_info->name = PLUGIN_NAME;
	a_info->version = 1;
	return !a_skse->IsEditor();
}

extern "C" __declspec(dllexport) constinit auto SKSEPlugin_Version = SpeechBrokerBuild::Version();

extern "C" __declspec(dllexport) bool SKSEPlugin_Load(const SKSE::LoadInterface* a_skse)
{
	SKSE::Init(a_skse);

	const auto own = ThisModuleFolder() / kOwnFolder;

	if (auto directory = SKSE::log::log_directory(); directory) {
		*directory /= PLUGIN_NAME;
		*directory += ".log";
		Log::OpenFile(*directory);
	}

	// The text first, so that a mistake in the settings is legible. At this
	// point the language can only be the one the game runs in - the file that
	// could name another has not been read yet - so the table is laid again
	// below if it turns out to name one.
	Log::LoadTable(own / kLocalizationFolder, kTableName, ResolveLanguage("auto"));
	Log::Info("$SBWHISPERRU_LOG_PLUGIN_LOADED", PLUGIN_NAME, PLUGIN_VERSION, own);

	auto settings = LoadSettings(own);
	Log::SetLevel(settings.logLevel);
	if (settings.language != "auto") {
		Log::LoadTable(own / kLocalizationFolder, kTableName, ResolveLanguage(settings.language));
	}

	for (auto& model : settings.models) {
		// Never freed, on purpose: the adapter may abandon a model's dispatch
		// thread after stopMs rather than kill it, and the state an abandoned
		// thread can still reach must outlive everything.
		Models().push_back(new ModelShim(model));
		Log::Info("$SBWHISPERRU_LOG_MODEL", model.id, model.name, model.declaredClass,
			model.weightsRelative, model.source);
	}
	modelsPublished.store(true);
	if (settings.models.empty()) {
		Log::Warn("$SBWHISPERRU_LOG_NO_MODELS", own);
	}

	// Only SKSE's own channel can be taken here: the adapter is not loaded yet
	// (see the top of this file). The listener for the adapter goes up at
	// kPostLoad, which is still two messages ahead of the broadcast.
	if (auto* messaging = SKSE::GetMessagingInterface()) {
		messaging->RegisterListener(OnSkseMessage);
	} else {
		Log::Error("$SBWHISPERRU_LOG_NO_MESSAGING");
	}
	return true;
}

// Read-only capability discovery. No model loading or device activation.
// All strings stay inside the caller's buffer. Return UTF-8 bytes excluding NUL.
extern "C" __declspec(dllexport) std::uint32_t SpeechBrokerVoiceStatusV1(
	char* output, std::uint32_t capacity) noexcept
{
	try {
		static const auto session = [] {
			GUID guid{};
			wchar_t text[40]{};
			if (FAILED(CoCreateGuid(&guid)) || !StringFromGUID2(guid, text, 40)) {
				return std::string{};
			}
			std::string id;
			for (auto c : text) {
				if (!c) {
					break;
				}
				id.push_back(static_cast<char>(c));
			}
			return id;
		}();
		if (!output || session.empty()) {
			return 0;
		}
		std::string active;
		if (modelsPublished.load()) {
			for (const auto* model : WhisperRu::Models()) {
				if (model->Ready()) {
					active = model->Id();
					break;
				}
			}
		}
		using json = nlohmann::json;
		const json status{
			{ "protocol", 1 }, { "sessionId", session }, { "model", active },
			{ "gameAsr", !active.empty() }, { "asr", false }, { "tts", false },
			{ "audio", false }, { "speakListen", false },
			{ "languages", json::array({ "ru" }) }, { "voices", json::array() },
			{ "issues", json::array({ "dialogue_unavailable" }) },
			{ "operations", json::array({ "status" }) }
		};
		const auto bytes = status.dump();
		if (capacity <= bytes.size()) {
			return 0;
		}
		std::memcpy(output, bytes.c_str(), bytes.size() + 1);
		return static_cast<std::uint32_t>(bytes.size());
	} catch (...) {
		return 0;
	}
}
