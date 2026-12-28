#pragma once

#include "Recogniser.h"

#include <chrono>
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

		bool Review(const std::vector<Piece>& pieces, std::chrono::milliseconds elapsed,
			std::uint32_t deadlineMs) const
		{
			// The score is the geometric mean of token probabilities.
			// One recorded command crossed 2/3 solely by moving inside
			// the 20 ms capture block. Use the whole low-score range.
			// Only recheck a weak single fragment if there is still time
			// for another decode of the same size. Zero means unbounded.
			return !sentences.empty() && pieces.size() == 1 &&
			       pieces.front().score >= 0.0f && pieces.front().score < 0.70f &&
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
