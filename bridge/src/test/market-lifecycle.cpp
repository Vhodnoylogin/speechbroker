#include "bus/Utterance.h"
#include "bus/UtteranceStore.h"
#include "core/Loc.h"
#include "market/MarketRegistry.h"

#include <spdlog/spdlog.h>

#include <chrono>
#include <cstdio>
#include <functional>
#include <future>
#include <latch>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

namespace
{
	using SpeechBroker::MarketRegistry;
	using SpeechBroker::Utterance;
	using SpeechBrokerMarketAPI::MarketInfo;
	using SpeechBrokerMarketAPI::Packet;
	using Handler = std::function<void(const Packet&)>;
	using namespace std::chrono_literals;

	void Require(bool a_ok, const char* a_message)
	{
		if (!a_ok) {
			throw std::runtime_error(a_message);
		}
	}

	void Invoke(const Packet& a_packet, void* a_user)
	{
		(*static_cast<Handler*>(a_user))(a_packet);
	}

	bool Register(const char* a_id, Handler& a_handler)
	{
		MarketInfo info;
		info.id = a_id;
		return MarketRegistry::Get().Register(info, &Invoke, &a_handler);
	}

	void Registration()
	{
		auto& registry = MarketRegistry::Get();
		Handler idle = [](const Packet&) {};
		Require(Register("market", idle), "valid registration refused");
		Require(!Register("market", idle), "duplicate id accepted");
		Require(!Register("", idle), "empty id accepted");
		MarketInfo info;
		info.id = "old-contract";
		info.contract = 0;
		Require(!registry.Register(info, &Invoke, &idle), "wrong contract accepted");
		info.id = "null-callback";
		info.contract = SpeechBrokerMarketAPI::kInterfaceVersion;
		Require(!registry.Register(info, nullptr, nullptr), "null callback accepted");
		Require(registry.Count() == 1, "refused registration changed roster");
		registry.Unregister("absent");
		registry.Unregister("market");
		Require(registry.Count() == 0, "unregister left market registered");
	}

	void Snapshot()
	{
		auto& registry = MarketRegistry::Get();
		auto& store = SpeechBroker::UtteranceStore::Get();
		Utterance utterance;
		utterance.text = "close the door";
		utterance.topic = "world";
		utterance.state["fixture.mode"] = "game";
		const auto id = store.Add(std::move(utterance));
		const auto stored = store.Find(id);
		std::vector<std::string> order;
		bool firstPacket = false;
		bool secondPacket = false;
		Handler first = [&](const Packet& packet) {
			order.push_back("aaa");
			firstPacket = packet.id == id && packet.handedOut == 0 &&
				std::string(packet.text) == "close the door" &&
				std::string(packet.topic) == "world" &&
				packet.stateCount == static_cast<std::int32_t>(stored->state.size());
			for (std::int32_t i = 0; i < packet.stateCount; ++i) {
				const auto found = stored->state.find(packet.stateKeys[i]);
				firstPacket = firstPacket && found != stored->state.end() &&
					found->second == packet.stateValues[i];
			}
			store.MarkHandedOut(id, "aaa");
		};
		Handler second = [&](const Packet& packet) {
			order.push_back("zzz");
			secondPacket = packet.handedOut == 0 && registry.HandOutState(id) == 1;
		};
		Register("zzz", second);
		Register("aaa", first);
		registry.Offer(*stored);
		Require(order == std::vector<std::string>{ "aaa", "zzz" }, "offer order changed");
		Require(firstPacket && secondPacket, "packet snapshot or live handout state changed");
		Require(registry.HandOutState(-1) == -1, "forgotten packet became unclaimed");
	}

	void UnregisterPeer()
	{
		auto& registry = MarketRegistry::Get();
		int retiredCalls = 0;
		Handler retired = [&](const Packet&) { ++retiredCalls; };
		Handler first = [&](const Packet&) { registry.Unregister("zzz"); };
		Register("aaa", first);
		Register("zzz", retired);
		registry.Offer(Utterance{});
		Require(retiredCalls == 0, "called a market unregistered by an earlier callback");
	}

	void ReplacePeer()
	{
		auto& registry = MarketRegistry::Get();
		int oldCalls = 0;
		int newCalls = 0;
		bool replaced = false;
		Handler oldMarket = [&](const Packet&) { ++oldCalls; };
		Handler replacement = [&](const Packet&) { ++newCalls; };
		Handler first = [&](const Packet&) {
			if (!replaced) {
				registry.Unregister("zzz");
				replaced = Register("zzz", replacement);
			}
		};
		Register("aaa", first);
		Register("zzz", oldMarket);
		registry.Offer(Utterance{});
		Require(replaced, "could not replace an unregistered market");
		Require(oldCalls == 0 && newCalls == 0, "replacement inherited the current offer");
		registry.Offer(Utterance{});
		Require(oldCalls == 0 && newCalls == 1, "next packet reached the wrong registration");
	}

	void Clear()
	{
		auto& registry = MarketRegistry::Get();
		int retiredCalls = 0;
		Handler first = [&](const Packet&) { registry.Clear(); };
		Handler retired = [&](const Packet&) { ++retiredCalls; };
		Register("aaa", first);
		Register("zzz", retired);
		registry.Offer(Utterance{});
		Require(retiredCalls == 0 && registry.Count() == 0, "clear left a pending callback live");
	}

	void SelfUnregister()
	{
		auto& registry = MarketRegistry::Get();
		int selfCalls = 0;
		int peerCalls = 0;
		Handler self = [&](const Packet&) {
			++selfCalls;
			registry.Unregister("aaa");
		};
		Handler peer = [&](const Packet&) { ++peerCalls; };
		Register("aaa", self);
		Register("zzz", peer);
		registry.Offer(Utterance{});
		registry.Offer(Utterance{});
		Require(selfCalls == 1 && peerCalls == 2, "self-unregister affected another market");
	}

	void Exception()
	{
		auto& registry = MarketRegistry::Get();
		int failures = 0;
		int peerCalls = 0;
		Handler failing = [&](const Packet&) {
			++failures;
			throw std::runtime_error("market failure");
		};
		Handler peer = [&](const Packet&) { ++peerCalls; };
		Register("aaa", failing);
		Register("zzz", peer);
		registry.Offer(Utterance{});
		registry.Offer(Utterance{});
		Require(failures == 2 && peerCalls == 2, "throwing market interrupted another market");
	}

	void UnregisterWaits()
	{
		auto& registry = MarketRegistry::Get();
		std::latch entered{ 1 };
		std::latch attempted{ 2 };
		std::promise<void> firstFinished;
		auto firstFinishedFuture = firstFinished.get_future();
		std::promise<void> secondFinished;
		auto secondFinishedFuture = secondFinished.get_future();
		int calls = 0;
		bool returnedWhileActive = false;
		Handler active = [&](const Packet&) {
			++calls;
			entered.count_down();
			attempted.wait();
			returnedWhileActive = firstFinishedFuture.wait_for(100ms) == std::future_status::ready;
			returnedWhileActive = secondFinishedFuture.wait_for(100ms) == std::future_status::ready ||
				returnedWhileActive;
		};
		Register("market", active);
		auto unregister = [&](std::promise<void>& finished) {
			entered.wait();
			attempted.count_down();
			registry.Unregister("market");
			finished.set_value();
		};
		std::jthread firstWorker([&] { unregister(firstFinished); });
		std::jthread secondWorker([&] { unregister(secondFinished); });
		registry.Offer(Utterance{});
		firstWorker.join();
		secondWorker.join();
		Require(!returnedWhileActive, "unregister returned while its callback was active");
		registry.Offer(Utterance{});
		Require(calls == 1, "callback started after unregister returned");
	}

	void UnregisterPending()
	{
		auto& registry = MarketRegistry::Get();
		std::latch entered{ 1 };
		std::latch attempted{ 1 };
		std::promise<void> finished;
		auto finishedFuture = finished.get_future();
		bool firstRound = true;
		bool returnedWhileActive = false;
		int peerCalls = 0;
		Handler first = [&](const Packet&) {
			if (!firstRound) {
				return;
			}
			firstRound = false;
			entered.count_down();
			attempted.wait();
			returnedWhileActive = finishedFuture.wait_for(100ms) == std::future_status::ready;
		};
		Handler peer = [&](const Packet&) { ++peerCalls; };
		Register("aaa", first);
		Register("zzz", peer);
		std::jthread worker([&] {
			entered.wait();
			attempted.count_down();
			registry.Unregister("zzz");
			finished.set_value();
		});
		registry.Offer(Utterance{});
		worker.join();
		Require(!returnedWhileActive, "off-thread unregister did not wait for the round");
		Require(peerCalls == 1, "off-thread unregister changed the already active round");
		registry.Offer(Utterance{});
		Require(peerCalls == 1, "pending market was not removed after the round");
	}
}

int main(int argc, char** argv)
{
	spdlog::set_level(spdlog::level::off);
	SpeechBroker::Loc::Load({}, "english");
	const std::vector<std::pair<std::string, void (*)()>> cases{
		{ "registration", Registration }, { "snapshot", Snapshot },
		{ "unregister-peer", UnregisterPeer }, { "replace-peer", ReplacePeer },
		{ "clear", Clear }, { "self-unregister", SelfUnregister },
		{ "exception", Exception }, { "unregister-waits", UnregisterWaits },
		{ "unregister-pending", UnregisterPending }
	};
	int ran = 0;
	int failed = 0;
	for (const auto& [name, test] : cases) {
		if (argc > 1 && name != argv[1]) {
			continue;
		}
		++ran;
		MarketRegistry::Get().Clear();
		try {
			test();
			std::printf("PASS %s\n", name.c_str());
		} catch (const std::exception& error) {
			++failed;
			std::printf("FAIL %s: %s\n", name.c_str(), error.what());
		}
		MarketRegistry::Get().Clear();
	}
	return ran > 0 && failed == 0 ? 0 : 1;
}
