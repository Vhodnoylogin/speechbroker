#pragma once

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <mutex>
#include <optional>
#include <unordered_map>

namespace SpeechBroker
{
	// A quest and an external observer can request a check at the same time.
	// Each delayed ping and deadline belongs to one float-exact Papyrus token.
	class DeliveryProbe
	{
	public:
		using Clock = std::chrono::steady_clock;
		static constexpr auto delay = std::chrono::seconds(2);
		static constexpr auto window = std::chrono::seconds(5);

		std::int32_t Begin(Clock::time_point now = Clock::now())
		{
			std::lock_guard lock(_mutex);
			do {
				_next = _next >= 16'000'000 ? 1 : _next + 1;
			} while (_pending.contains(_next));
			_pending.emplace(_next, Check{ now + delay + window, std::nullopt });
			return _next;
		}

		bool Sent(std::int32_t token, Clock::time_point now = Clock::now())
		{
			std::lock_guard lock(_mutex);
			const auto it = _pending.find(token);
			if (it == _pending.end() || it->second.sent || now >= it->second.deadline) {
				return false;
			}
			it->second.sent = now;
			it->second.deadline = std::min(it->second.deadline, now + window);
			return true;
		}

		std::optional<std::int64_t> Answer(std::int32_t token, Clock::time_point now = Clock::now())
		{
			std::lock_guard lock(_mutex);
			const auto it = _pending.find(token);
			if (it == _pending.end() || !it->second.sent ||
				now < *it->second.sent || now >= it->second.deadline) {
				return std::nullopt;
			}
			const auto elapsed = now - *it->second.sent;
			_pending.erase(it);
			return std::chrono::duration_cast<std::chrono::milliseconds>(elapsed).count();
		}

		bool Expire(std::int32_t token)
		{
			std::lock_guard lock(_mutex);
			return _pending.erase(token) != 0;
		}

	private:
		struct Check
		{
			Clock::time_point deadline;
			std::optional<Clock::time_point> sent;
		};

		std::mutex _mutex;
		std::int32_t _next{ 0 };
		std::unordered_map<std::int32_t, Check> _pending;
	};
}
