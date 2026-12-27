#pragma once

#include <condition_variable>
#include <cstdint>
#include <mutex>
#include <thread>

namespace Voice
{
	// The bridge may change its mind during device startup, or before DataLoaded.
	// One worker owns all slow Start/Stop calls. A negative edge immediately
	// fences off results, including a final pass issued when Ears::Stop drains.
	class CaptureControl
	{
	public:
		void Request(bool active)
		{
			std::lock_guard lock(_mutex);
			if (active != _requested) {
				_requested = active;
				_firstTurn = 0;
				++_revision;
				_wake.notify_one();
			}
		}

		bool CanPublish(std::int64_t turn) const
		{
			std::lock_guard lock(_mutex);
			return _firstTurn > 0 && turn >= _firstTurn;
		}

		// Final shutdown from an owner that can wait. A bridge callback
		// still uses the nonblocking Request(false) path.
		void End()
		{
			Request(false);
			_worker = std::jthread{};  // request stop and join, including source.Stop()
		}

		// Called once, after model registration. Source outlives this object.
		template <class Source>
		void Attach(Source& source)
		{
			_worker = std::jthread([this, &source](std::stop_token stop) {
				std::uint64_t applied = 0;
				bool running = false;
				std::unique_lock lock(_mutex);
				while (_wake.wait(lock, stop, [&] { return applied != _revision; })) {
					if (running) {
						// Even off-on between two wakes starts a fresh capture epoch.
						lock.unlock();
						source.Stop();
						lock.lock();
						running = false;
					}
					applied = _revision;
					if (!_requested || stop.stop_requested()) {
						continue;
					}
					_firstTurn = source.NextTurnId();
					lock.unlock();
					try {
						running = source.Start();
					} catch (...) {
						source.Stop();
					}
					lock.lock();
					if (!running) {
						_firstTurn = 0;
					}
				}
				_firstTurn = 0;
				lock.unlock();
				if (running) {
					source.Stop();
				}
			});
		}

	private:
		mutable std::mutex _mutex;
		std::condition_variable_any _wake;
		bool _requested{ false };
		std::uint64_t _revision{ 0 };
		std::int64_t _firstTurn{ 0 };
		std::jthread _worker;  // joined before destruction of the state above
	};
}
