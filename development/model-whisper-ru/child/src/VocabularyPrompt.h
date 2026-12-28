#pragma once

#include "Recogniser.h"

#include <chrono>
#include <cmath>
#include <string_view>

namespace WhisperRu::Child
{
	// Whisper continues a prompt as if it were already spoken. A list
	// ending in a bare verb can change an imperative into a statement.
	// Keep both renderings of the same vocabulary, never the player's audio.
	struct VocabularyPrompt
	{
		std::string list;
		std::string sentences;

		void Set(const Recogniser::Options& options, const std::vector<std::string>& phrases)
		{
			list.clear();
			sentences.clear();
			const bool split = options.language == "ru" && options.modelId == "whisper-ru-small";
			for (const auto& phrase : phrases) {
				if (phrase.empty()) {
					continue;
				}
				if (!list.empty()) {
					list += ", ";
				}
				list += phrase;
				if (split) {
					AppendSentence(phrase);
				}
			}
			if (sentences == list) {
				sentences.clear();
			}
		}

		const std::string& First() const { return sentences.empty() ? list : sentences; }

		// At 16 kHz the start of a short command can be much quieter
		// than the stressed syllable. Keep the list on the first pass
		// in this case, even on hosts too slow for a review. Measure
		// from the first non-dither sample, never trim or change the PCM.
		bool SoftLead(const std::vector<float>& samples) const
		{
			constexpr std::size_t frame = 320;  // 20 ms
			constexpr std::size_t lead = 15 * frame;
			constexpr double floor = 120.0 / 32768.0;
			if (sentences.empty() || samples.size() < lead + frame || samples.size() > 32000) {
				return false;
			}
			std::size_t offset = 0;
			while (offset < samples.size() && std::abs(samples[offset]) <= 2.0f / 32768.0f) {
				++offset;
			}
			for (std::size_t i = offset; i + frame <= samples.size(); i += frame) {
				double energy = 0.0;
				for (std::size_t j = i; j < i + frame; ++j) {
					const double value = samples[j];
					energy += value * value;
				}
				if (energy >= frame * floor * floor) {
					return i - offset >= lead;
				}
			}
			return false;
		}

		// Moving the same quiet command by a few samples can change
		// Whisper's mel frames enough to lose a word. Leave complete
		// hops of digital silence and preserve every nonzero sample,
		// including dither below the SoftLead measurement threshold.
		static constexpr std::size_t hop = 160;  // 10 ms at 16 kHz
		static std::size_t AlignedStart(const std::vector<float>& samples)
		{
			std::size_t zeros = 0;
			while (zeros < samples.size() && samples[zeros] == 0.0f) {
				++zeros;
			}
			return zeros == samples.size() ? 0 : zeros % hop;
		}

		bool Review(const std::vector<Piece>& pieces, std::chrono::milliseconds elapsed,
			std::uint32_t deadlineMs) const
		{
			// The score is the geometric mean of token probabilities.
			// Quiet leads have already been handled, so there is no
			// need to retry stronger readings to cover their jitter.
			// Only recheck a weak single fragment if there is still time
			// for another decode of the same size. Zero means unbounded.
			return !sentences.empty() && pieces.size() == 1 &&
			       pieces.front().score >= 0.0f && pieces.front().score < 2.0f / 3.0f &&
			       (deadlineMs == 0 || 2 * elapsed < std::chrono::milliseconds(deadlineMs));
		}

	private:
		void AppendSentence(const std::string& phrase)
		{
			const auto start = phrase.find_first_not_of(" \t\r\n");
			if (start == std::string::npos) {
				return;
			}
			const auto end = phrase.find_last_not_of(" \t\r\n");
			const auto text = std::string_view(phrase).substr(start, end - start + 1);
			if (!sentences.empty()) {
				sentences += " ";
			}
			// Russian letters occupy two UTF-8 bytes. Preserve all other
			// bytes, including mixed case in names and abbreviations.
			constexpr std::string_view lower = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя";
			constexpr std::string_view upper = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ";
			static_assert(lower.size() == upper.size());
			const auto first = lower.find(text.substr(0, 2));
			if (text.size() >= 2 && first != std::string_view::npos && first % 2 == 0) {
				sentences += upper.substr(first, 2);
				sentences += text.substr(2);
			} else {
				sentences += text;
			}
			if (std::string_view(".!?").find(text.back()) == std::string_view::npos &&
			    !text.ends_with("…")) {
				sentences += '.';
			}
		}
	};
}
