#pragma once

#include "speechbroker-adapter.h"

#include <cstdint>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

namespace SpeechBroker
{
	// The reception desk of the bridge for adapters. The bridge knows no external
	// program at all: adapters are mods like any other, they come by themselves
	// and name themselves.
	//
	// Jobs are handed over by calling a callback right in the thread of the caller,
	// so an adapter is obliged only to put the job into a queue of its own and
	// return.
	//
	// The state lock is released before dispatch. The dispatch gate orders callbacks
	// with registration changes and allows a callback to call back into the bridge.
	class AdapterHost final : public SpeechBrokerAPI::ISpeechBroker
	{
	public:
		static AdapterHost& Get();

		std::uint32_t Version() const override { return SpeechBrokerAPI::kInterfaceVersion; }

		bool         Register(const SpeechBrokerAPI::AdapterInfo& a_info, SpeechBrokerAPI::JobCallback a_onJob, void* a_user) override;
		void         Unregister(const char* a_id) override;
		std::int32_t PushUtterance(const char* a_adapterId, const SpeechBrokerAPI::UtteranceIn& a_utterance) override;
		bool         SourceOf(const char* a_capability, char* a_out,
		                 std::int32_t a_outSize) const override;

		// For the menu and the scripts.
		bool                     SetSource(const std::string& a_capability, const std::string& a_adapter);
		std::string              Source(const std::string& a_capability) const;
		std::vector<std::string> AdapterIds() const;
		void                     ReloadConfig();
		void                     PauseListening(bool paused);
		bool                     ListeningPaused() const;

		// The answer of a model and the outcome of speaking: the event carries only a
		// number, so the subscriber comes here for the content.
		std::string Answer(std::int32_t a_requestId) const;
		std::string SpeechResult(std::int32_t a_speechId) const;

		void PushAnswer(const char* a_adapterId, std::int32_t a_requestId, bool a_ok,
			const char* a_payload) override;
		void PushSpeechDone(const char* a_adapterId, std::int32_t a_speechId, bool a_ok,
			bool a_interrupted) override;

		void         SendVocabulary(const std::vector<std::string>& a_phrases);
		std::int32_t SendSpeak(const std::string& a_text, const std::string& a_voice, std::int32_t a_priority);
		void         SendStop(std::int32_t a_speechId);
		std::int32_t SendAsk(const std::string& a_service, const std::string& a_payload);

	private:
		AdapterHost() = default;

		struct Entry
		{
			std::string              name;
			std::vector<std::string> provides;
			SpeechBrokerAPI::JobCallback    onJob{ nullptr };
			void*                    user{ nullptr };
			std::uint64_t            order{ 0 };
			bool                     active{ false };
			bool                     notified{ false };
			// The contract version declared at the handshake. The bridge does not read
			// fields that did not yet exist in that version.
			std::uint32_t            contract{ 0 };
		};

		// A job gathered under the lock and sent out without it. The strings belong to
		// the job itself: the pointers inside SpeechBrokerAPI::Job live only for the length
		// of the call, and the call happens after the lock has been let go.
		struct Outgoing
		{
			Outgoing(const std::string& id, const Entry& entry, std::int32_t job) :
				adapter(id), registration(entry.order), kind(job) {}

			std::string              adapter;
			std::uint64_t            registration;
			std::int32_t             kind;
			bool                     active{ false };
			std::string              text;
			std::string              service;
			std::string              payload;
			std::int32_t             speechId{ 0 };
			std::int32_t             requestId{ 0 };
			std::vector<std::string> phrases;

			void Send(SpeechBrokerAPI::JobCallback onJob, void* user) const;
		};

		void Dispatch(const std::vector<Outgoing>& a_jobs);

		// Job numbers are local to their kind. The original registration owns
		// each pending result even after a change of the selected source.
		using Owners = std::unordered_map<std::int32_t, std::uint64_t>;
		bool Complete(Owners& pending, const char* adapter, std::int32_t id);  // caller holds _mutex

		// The rule "who is the source for a capability", separated from its
		// consequences. A pure function of which adapters there are, of what the menu
		// forced and of the names from the settings: it can be read and checked
		// without thinking about locks, jobs and the log. The rule used to be
		// tangled up with them.
		static std::unordered_map<std::string, std::string> Choose(
			const std::unordered_map<std::string, Entry>&       a_adapters,
			const std::unordered_map<std::string, std::string>& a_overrides);

		// Applies Choose: switches who is active and hands back the jobs instead of
		// sending them. The caller is obliged to let the lock go and only then call
		// Dispatch.
		[[nodiscard]] std::vector<Outgoing> RecomputeSources();

		// Acquire before _mutex. Never hold _mutex across a callback.
		std::recursive_mutex                        _dispatchMutex;
		mutable std::mutex                           _mutex;
		std::unordered_map<std::string, Entry>       _adapters;
		std::unordered_map<std::string, std::string> _sources;
		std::unordered_map<std::string, std::string> _overrides;
		bool                                        _paused{ false };

		// The event carries only a number, so the answer itself and the outcome of
		// speaking have to lie somewhere until the subscriber comes for them.
		std::unordered_map<std::int32_t, std::string> _answers;
		std::unordered_map<std::int32_t, std::string> _speechResults;
		Owners                                       _speaking;
		Owners                                       _requests;
		std::uint64_t                                _order{ 0 };
		std::int32_t                                 _nextSpeech{ 1 };
		std::int32_t                                 _nextRequest{ 1 };
	};
}
