#pragma once

#include "Wire.h"

#include <cstring>

namespace WhisperRu::Child
{
	// The final pass may already be waiting in the pipe when the
	// interim completes. These two frames can contain identical PCM
	// because the adapter removes the entire closing pause on both.
	struct QueuedInterim
	{
		Wire::Request input;
		Wire::Reply output;

		static bool Eligible(const Wire::Request& request, const Wire::Reply& reply)
		{
			return request.final == 0 && request.turnId > 0 && request.utteranceId > 0 &&
			       request.serial > 0 && request.lostSamples == 0 && !request.samples.empty() &&
			       reply.utteranceId == request.utteranceId && reply.serial == request.serial &&
			       reply.status == Wire::kStatusOk && reply.lostSamples == 0 &&
			       reply.failed.empty() && !reply.fragments.empty();
		}

		bool Matches(const Wire::Request& next) const
		{
			return next.final == 1 && next.turnId == input.turnId &&
			       next.utteranceId > input.utteranceId && next.serial > 1 &&
			       next.serial - 1 == input.serial && next.lostSamples == 0 &&
			       next.samples.size() == input.samples.size() &&
			       std::memcmp(input.samples.data(), next.samples.data(),
			           next.samples.size() * sizeof(float)) == 0;
		}
	};
}
