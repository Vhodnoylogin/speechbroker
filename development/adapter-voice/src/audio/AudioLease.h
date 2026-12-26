#pragma once

#include <Windows.h>

namespace Voice
{
	// Existence, not the signalled state, reserves audio in this Windows session.
	// The last handle is closed by the OS even on abnormal process termination.
	// Audiolab's voice_io.py uses the same name before capture and playback.
	class AudioLease
	{
	public:
		AudioLease() noexcept
		{
			_handle = CreateEventW(nullptr, TRUE, FALSE, L"Local\\SpeechBroker.Audio.v1");
			if (_handle && GetLastError() == ERROR_ALREADY_EXISTS) {
				CloseHandle(_handle);
				_handle = nullptr;
			}
		}

		~AudioLease()
		{
			if (_handle) {
				CloseHandle(_handle);
			}
		}

		AudioLease(const AudioLease&) = delete;
		AudioLease& operator=(const AudioLease&) = delete;
		explicit operator bool() const noexcept { return _handle != nullptr; }

	private:
		HANDLE _handle{ nullptr };
	};
}
