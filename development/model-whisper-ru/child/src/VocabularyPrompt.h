#pragma once

#include "Recogniser.h"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <span>
#include <string_view>

namespace WhisperRu::Child
{
	// Whisper continues a prompt as if it were already spoken. A list
	// ending in a bare verb can change an imperative into a statement.
	// Keep only the renderings of the vocabulary, never the player's audio.
	struct VocabularyPrompt
	{
		std::string list;
		std::string sentences;
		std::string closedList;
		std::string alternatives;

		void Set(const Recogniser::Options& options, const std::vector<std::string>& phrases)
		{
			list.clear();
			sentences.clear();
			closedList.clear();
			alternatives.clear();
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
			// Turbo can continue an unterminated list across a quiet
			// onset and miss a short word. On CPU use the same closed
			// alternatives with or without noise before the first word.
			if (options.language == "ru" && options.modelId == "whisper-ru-turbo") {
				if (options.device == "cpu") {
					SetAlternatives(phrases);
					if (!alternatives.empty()) {
						return;
					}
				}
				const auto last = list.find_last_not_of(" \t\r\n");
				if (last != std::string::npos && std::string_view(",;:").find(list[last]) == std::string_view::npos) {
					closedList = list;
					if (!Terminated(std::string_view(list).substr(0, last + 1))) {
						closedList.insert(last + 1, 1, '.');
					}
				}
			}
		}

		const std::string& First() const
		{
			if (!alternatives.empty()) {
				return alternatives;
			}
			return sentences.empty() ? list : sentences;
		}

		struct Selection
		{
			const std::string& text;
			std::size_t skip;
			bool allowReview;
		};

		Selection Select(const std::vector<float>& samples) const
		{
			// Only Turbo measures a short utterance after its digital
			// padding. A one-sample change in the prefix must not change
			// the decision at two seconds, or trim the first quiet word.
			const bool turbo = !closedList.empty() || !alternatives.empty();
			const auto zeros = turbo ? DigitalLead(samples) : 0;
			if (!SoftLead(std::span(samples).subspan(zeros))) {
				return { First(), 0, !sentences.empty() };
			}
			// Keeping whole hops helps Small. Turbo instead needs the
			// same start for every placement of the same quiet syllable.
			if (turbo) {
				return { alternatives.empty() ? closedList : alternatives, zeros, false };
			}
			return { list, AlignedStart(samples), false };
		}

		// At 16 kHz the first word can be quieter than the stressed
		// syllable. Ignore dither only for the energy measurement.
		// Select may skip exact zeros but keeps every nonzero sample.
		bool SoftLead(std::span<const float> samples) const
		{
			constexpr std::size_t frame = 320;  // 20 ms
			constexpr std::size_t lead = 15 * frame;
			constexpr double floor = 120.0 / 32768.0;
			if ((sentences.empty() && closedList.empty() && alternatives.empty()) ||
			    samples.size() < lead + frame || samples.size() > 32000) {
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

		// Small needs complete hops of digital silence. Moving a quiet
		// command by a few samples can otherwise change the mel frames
		// enough to lose a word.
		static constexpr std::size_t hop = 160;  // 10 ms at 16 kHz
		static std::size_t AlignedStart(const std::vector<float>& samples)
		{
			return DigitalLead(samples) % hop;
		}

		static std::size_t DigitalLead(const std::vector<float>& samples)
		{
			std::size_t zeros = 0;
			while (zeros < samples.size() && samples[zeros] == 0.0f) {
				++zeros;
			}
			return zeros == samples.size() ? 0 : zeros;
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
		void SetAlternatives(const std::vector<std::string>& phrases)
		{
			// Prefer longer hints first so the longer form of a pair
			// cannot end the prompt. Never rank hints by a transcript.
			std::vector<std::string_view> hints;
			for (const auto& phrase : phrases) {
				const auto first = phrase.find_first_not_of(" \t\r\n");
				if (first != std::string::npos) {
					const auto last = phrase.find_last_not_of(" \t\r\n");
					hints.push_back(std::string_view(phrase).substr(first, last - first + 1));
				}
			}
			if (hints.size() < 2) {
				return;
			}
			std::stable_sort(hints.begin(), hints.end(), [](auto a, auto b) {
				return std::count(a.begin(), a.end(), ' ') > std::count(b.begin(), b.end(), ' ');
			});
			// Pauses helped preserve "не" in short pairs and improved
			// wording through the 12-hint check. Long chains of pauses
			// made Turbo repeat neighbouring commands. Use one sentence
			// for a larger vocabulary. Neither form discards hints.
			constexpr std::size_t separatePauses = 12;
			for (std::size_t i = 0; i < hints.size(); ++i) {
				const auto phrase = hints[i];
				if (!alternatives.empty()) {
					alternatives += ' ';
				}
				alternatives += phrase;
				if (!Terminated(phrase) && std::string_view(",;:").find(phrase.back()) == std::string_view::npos) {
					if (hints.size() <= separatePauses) {
						alternatives += "...";
					} else {
						alternatives += i + 1 == hints.size() ? '.' : ',';
					}
				}
			}
		}

		static bool Terminated(std::string_view text)
		{
			return std::string_view(".!?").find(text.back()) != std::string_view::npos ||
			       text.ends_with("…");
		}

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
			if (!Terminated(text)) {
				sentences += '.';
			}
		}
	};
}
