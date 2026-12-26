#include "wire/AdapterHost.h"

#include "bus/UtteranceStore.h"
#include "core/Config.h"
#include "core/DeliveryProbe.h"
#include "core/Events.h"
#include "core/Log.h"
#include "core/Scheduler.h"
#include "core/Settings.h"

#include <spdlog/sinks/ostream_sink.h>

#include <chrono>
#include <cstdio>
#include <functional>
#include <future>
#include <latch>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
	using namespace SpeechBroker;
	using namespace SpeechBrokerAPI;
	using namespace std::chrono_literals;
	using Handler = std::function<void(const Job&)>;
	auto& host = AdapterHost::Get();

	void Check(bool pass, const char* message)
	{
		if (!pass) {
			throw std::runtime_error(message);
		}
	}

	void OnJob(const Job& job, void* user)
	{
		(*static_cast<Handler*>(user))(job);
	}

	bool Add(const char* id, const char* offers, Handler& handler, std::uint32_t version = kInterfaceVersion)
	{
		return host.Register({ id, id, offers, version }, &OnJob, &handler);
	}

	void Listen()
	{
		std::vector<std::string> edges;
		Handler a = [&](const Job& job) {
			if (job.kind == kJobListen) {
				edges.push_back(job.active ? "+a" : "-a");
			}
		};
		Handler b = [&](const Job& job) {
			if (job.kind == kJobListen) {
				edges.push_back(job.active ? "+b" : "-b");
			}
		};
		Handler speaker = [](const Job& job) { Check(job.kind != kJobListen, "speaker given microphone"); };
		Check(Add("a", "asr, tts", a) && Add("b", "asr", b) && Add("c", "tts", speaker), "register");
		Check(edges == std::vector<std::string>{ "+a", "-b" }, "initial reserve not told to release");
		Check(!host.SetSource("asr", "c") && !host.SetSource("tts", "b"), "unsupported capability");
		Check(host.PushUtterance("b", {}) == 0 && host.PushUtterance("absent", {}) == 0, "inactive ASR");
		Check(host.SetSource("asr", "b") && host.SetSource("asr", "b"), "select b");
		Check(host.Source("tts") == "a" && host.Source("asr") == "b", "independent sources");
		Check(edges == std::vector<std::string>{ "+a", "-b", "-a", "+b" }, "release must precede grant");
		Check(host.PushUtterance("a", {}) == 0, "TTS owner still accepted as ASR");
		host.PauseListening(true);
		Check(host.ListeningPaused() && edges.back() == "-b" && host.Source("asr").empty(), "pause");
		Check(host.Source("tts") == "a" && !host.PushUtterance("b", {}), "pause still accepts input");
		host.PauseListening(false);
		Check(!host.ListeningPaused() && edges.back() == "+b" && host.Source("asr") == "b", "resume selected");
		Check(host.SetSource("asr", "") && edges.back() == "+a", "restore first adapter");
		Check(Add("a", "tts", a) && edges.back() == "+b", "withdraw ASR capability");
		host.Unregister("b");
		Check(host.Source("asr").empty(), "phantom source");
	}

	void Disabled()
	{
		Check(Config::Get().Load("adapter-no-listen.json"), "load settings");
		Settings::Reload();
		Check(!Settings::Get().logSpeechText && !Settings::Get().listen, "configuration defaults");
		Handler a = [](const Job& job) { Check(job.kind != kJobListen || !job.active, "ASR grant"); };
		Check(Add("a", "asr,tts", a) && host.SetSource("asr", "a"), "register while disabled");
		host.PauseListening(false);
		Check(host.Source("asr").empty() && host.Source("tts") == "a", "pause bypassed settings");
		Check(host.PushUtterance("a", {}) == 0, "input accepted while disabled");
	}

	void Registration()
	{
		auto& store = UtteranceStore::Get();
		Handler a = [](const Job&) {};
		Handler b = [](const Job&) {};
		Check(!Add("", "asr", a) && !Add("a", "asr", a, 0), "invalid registration");
		Check(Add("a", "asr", a) && !Add("a", "asr", b), "owner replacement");
		UtteranceIn in;
		in.text = "private-input";
		const auto first = host.PushUtterance("a", in);
		Check(first > 0, "active input rejected");
		in.refinesId = first;
		in.text = "private-revision";
		Check(host.PushUtterance("a", in) == first && store.Find(first)->text == in.text, "own revision");
		Check(Add("b", "asr", b) && host.SetSource("asr", "b"), "switch");
		Check(host.PushUtterance("b", in) == 0, "peer revision");
		in.refinesId = 0;
		in.supersedes = &first;
		in.supersedesCount = 1;
		const auto second = host.PushUtterance("b", in);
		Check(second > 0 && !store.Find(first)->supersededBy, "peer absorption");
		in.supersedes = &second;
		const auto third = host.PushUtterance("b", in);
		Check(third > 0 && store.Find(second)->supersededBy == third, "own absorption");
		host.Unregister("b");
		Check(Add("b", "asr", b, 2), "legacy registration");
		in.refinesId = third;
		Check(!host.PushUtterance("b", in), "reused id inherited earlier registration");
		in.refinesId = 0;
		in.supersedes = &third;
		in.complete = 0.1f;
		const auto legacy = host.PushUtterance("b", in);
		Check(legacy > 0 && store.Find(legacy)->complete == 1.0f && !store.Find(third)->supersededBy, "v2 tail");
	}

	void Speech()
	{
		struct Sink final : Events::Sink
		{
			std::vector<int> ids;
			void Send(const std::string& type, const std::string& text, float id) override
			{
				Check(type == "SpeechBroker_SpeechDone" && text.empty(), "unexpected event");
				ids.push_back(static_cast<int>(id));
			}
		} sink;
		Events::Install(&sink);
		int speaking = 0;
		int stopped = 0;
		Handler a = [&](const Job& job) {
			if (job.kind == kJobSpeak) {
				Check(std::string(job.text) == "private-output" && std::string(job.service) == "voice", "payload");
				speaking = job.speechId;
			} else if (job.kind == kJobStop) {
				stopped = job.speechId;
			}
		};
		Handler b = [](const Job& job) { Check(job.kind != kJobStop, "stop broadcast"); };
		Check(Add("a", "tts", a) && Add("b", "tts", b), "speakers");
		const auto one = host.SendSpeak("private-output", "voice", 3);
		Check(one > 0 && speaking == one, "speak routing");
		Check(host.SetSource("tts", "b"), "switch speaker");
		host.PushSpeechDone("b", one, true, false);
		Check(host.SpeechResult(one).empty() && sink.ids.empty(), "foreign completion");
		host.SendStop(one);
		Check(stopped == one, "stop must follow original owner");
		host.PushSpeechDone("a", one, false, true);
		host.PushSpeechDone("a", one, true, false);
		Check(host.SpeechResult(one) == "interrupted" && sink.ids == std::vector{ one }, "duplicate completion");
		const auto two = host.SendSpeak("private-output", "voice", 0);
		host.Unregister("b");
		Check(Add("b", "tts", b), "replace speaker");
		host.PushSpeechDone("b", two, true, false);
		Check(host.SpeechResult(two) == "failed" && sink.ids == std::vector{ one, two }, "owner lost");
		Events::Install(nullptr);
	}

	void Answers()
	{
		struct Sink final : Events::Sink
		{
			std::vector<int> ids;
			void Send(const std::string& type, const std::string& text, float id) override
			{
				Check(type == "SpeechBroker_Answer" && text.empty(), "answer leaked to event");
				ids.push_back(static_cast<int>(id));
			}
		} sink;
		Events::Install(&sink);
		int request = 0;
		Handler a = [&](const Job& job) {
			if (job.kind == kJobAsk) {
				Check(std::string(job.service) == "llm" && std::string(job.payload) == "private-question", "request");
				request = job.requestId;
			}
		};
		Handler b = [](const Job&) {};
		Check(Add("a", "llm", a) && Add("b", "llm", b), "model registration");
		const auto one = host.SendAsk("llm", "private-question");
		Check(one > 0 && request == one && host.SetSource("llm", "b"), "request routing");
		host.PushAnswer("b", one, true, "private-foreign");
		host.PushAnswer("a", one + 1, true, "private-unsolicited");
		Check(host.Answer(one).empty() && host.Answer(one + 1).empty() && sink.ids.empty(), "foreign answer accepted");
		host.PushAnswer("a", one, true, "private-answer");
		host.PushAnswer("a", one, true, "private-duplicate");
		Check(host.Answer(one) == "private-answer" && sink.ids == std::vector{ one }, "answer was replaced");
		const auto two = host.SendAsk("llm", "private-question");
		host.Unregister("b");
		Check(Add("b", "llm", b), "model replacement");
		host.PushAnswer("b", two, true, "private-late");
		Check(host.Answer(two).empty() && sink.ids == std::vector{ one, two }, "request survived owner");
		Handler listener = [](const Job& job) {
			if (job.kind == kJobAsk) {
				host.PushAnswer("ears", job.requestId, false, "");
			}
		};
		Check(Add("ears", "asr", listener), "listener registration");
		const auto three = host.SendAsk("asr", "private-query");
		Check(three > 0 && host.Answer(three).empty() && sink.ids == std::vector{ one, two, three },
			"immediate rejection did not complete the request");
		Events::Install(nullptr);
	}

	void Roundtrip()
	{
		DeliveryProbe probe;
		const auto start = DeliveryProbe::Clock::time_point{};
		const auto quest = probe.Begin(start);
		const auto external = probe.Begin(start + 1s);
		Check(quest != external && !probe.Answer(quest, start + 1s), "premature answer");
		Check(probe.Sent(quest, start + 2s) && probe.Sent(external, start + 3s), "independent pings");
		Check(!probe.Sent(quest, start + 3s) && !probe.Answer(-1, start + 3s), "bad token");
		Check(probe.Answer(external, start + 3030ms) == 30, "wrong start time");
		Check(!probe.Answer(external, start + 4s) && !probe.Expire(external), "duplicate completion");
		Check(!probe.Answer(quest, start + 7s) && probe.Expire(quest), "timeout hidden by peer");
		const auto stale = probe.Begin(start);
		Check(probe.Expire(stale) && !probe.Sent(stale, start + 8s), "delayed main-thread callback");
	}

	void Reentrant()
	{
		bool removed = false;
		Handler a = [&](const Job& job) {
			if (job.kind == kJobListen && !job.active) {
				removed = true;
				host.Unregister("b");
			}
		};
		Handler b = [](const Job& job) { Check(job.kind != kJobListen || !job.active, "stale grant"); };
		Check(Add("a", "asr", a) && Add("b", "asr", b) && host.SetSource("asr", "b"), "registration");
		Check(removed && host.Source("asr") == "a", "reentrant removal");
	}

	void UnregisterWaits()
	{
		std::latch entered(1), started(1), resume(1);
		Handler handler = [&](const Job& job) {
			if (job.kind == kJobVocabulary && job.phraseCount == 1) {
				entered.count_down();
				resume.wait();
			}
		};
		Check(Add("a", "asr", handler), "register");
		auto send = std::async(std::launch::async, [] { host.SendVocabulary({ "word" }); });
		entered.wait();
		auto remove = std::async(std::launch::async, [&] { started.count_down(); host.Unregister("a"); });
		started.wait();
		const auto blocked = remove.wait_for(60ms) == std::future_status::timeout;
		resume.count_down();
		send.get();
		remove.get();
		Check(blocked && host.Source("asr").empty(), "unregister returned during callback");
	}
}

int main(int argc, char** argv)
{
	std::ostringstream output;
	auto sink = std::make_shared<spdlog::sinks::ostream_sink_mt>(output);
	spdlog::set_default_logger(std::make_shared<spdlog::logger>("check", sink));
	spdlog::set_level(spdlog::level::trace);
	SpeechBroker::Loc::Load({}, "english");
	SpeechBroker::Log::SetShowSpeech(false);
	try {
		const std::string name = argc == 2 ? argv[1] : "";
		if (name == "listen") Listen();
		else if (name == "disabled") Disabled();
		else if (name == "registration") Registration();
		else if (name == "speech") Speech();
		else if (name == "answers") Answers();
		else if (name == "roundtrip") Roundtrip();
		else if (name == "reentrant") Reentrant();
		else if (name == "unregister-waits") UnregisterWaits();
		else throw std::runtime_error("unknown case");
		SpeechBroker::Scheduler::Get().Stop();
		Check(output.str().find("private-") == std::string::npos, "speech leaked into log");
	} catch (const std::exception& error) {
		SpeechBroker::Scheduler::Get().Stop();
		std::fprintf(stderr, "%s\n", error.what());
		return 1;
	}
	return 0;
}
