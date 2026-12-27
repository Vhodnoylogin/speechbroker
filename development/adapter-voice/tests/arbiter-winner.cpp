// The winning text, model, score and latency must describe one answer.
#include "models/Arbiter.h"

#include <cstdio>
#include <string>
#include <vector>

namespace
{
	using namespace Voice::Models;

	Reading Answer(const char* model, const char* words, float score, int latency)
	{
		Reading reading;
		reading.modelId = model;
		reading.latencyMs = latency;
		reading.status = SPEECHBROKERVOICE_OK;
		auto& piece = reading.fragments.emplace_back();
		piece.text = words;
		piece.endMs = 900;
		piece.score = score;
		return reading;
	}

	bool Check(const std::vector<Reading>& answers, const Reading& expected, int votes)
	{
		Reputations standings({});
		Arbiter arbiter({}, standings);
		const auto lane = arbiter.Merge(answers);
		if (lane.size() != 1 || lane.front().empty()) {
			return false;
		}
		const auto& winner = lane.front().front();
		return winner.agreed == votes && winner.model == expected.modelId &&
		       winner.raw == expected.fragments.front().score && winner.latencyMs == expected.latencyMs &&
		       winner.text == expected.fragments.front().text && winner.voters.front() == expected.modelId;
	}
}

int main()
{
	const auto weak = Answer("first", "door", 0.43f, 18);
	const auto strong = Answer("second", "door", 0.83f, 2123);
	const auto other = Answer("third", "wall", 0.98f, 302);
	if (!Check({ weak, strong }, strong, 2) || !Check({ strong, weak }, strong, 2) ||
		!Check({ weak, other }, other, 1) || !Check({ other, weak, strong }, strong, 2) ||
		!Check({ weak }, weak, 1)) {
		std::fputs("Wrong model metadata after arbitration\n", stderr);
		return 1;
	}
	return 0;
}
