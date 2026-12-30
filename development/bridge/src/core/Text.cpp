#include "Text.h"

#include <algorithm>
#include <cctype>
#include <string_view>
#include <vector>

namespace SpeechBroker
{
	// Code points, not bytes. Cyrillic takes two bytes in UTF-8, std::tolower does
	// not touch them, and an edit distance over bytes prices a capital letter by
	// which half of the block it sits in: one Russian capital cost 1 byte out of
	// 23 and another cost 2 out of 19. Case-insensitivity did not work for Russian
	// at all, and every threshold meant something other than it seemed to.
	std::u32string Text::Decode(const std::string& a_text)
	{
		std::u32string out;
		out.reserve(a_text.size());
		for (std::size_t i = 0; i < a_text.size();) {
			const auto lead = static_cast<unsigned char>(a_text[i]);
			std::size_t extra = 0;
			char32_t    point = lead;
			if (lead >= 0xF0) {
				extra = 3;
				point = lead & 0x07u;
			} else if (lead >= 0xE0) {
				extra = 2;
				point = lead & 0x0Fu;
			} else if (lead >= 0xC0) {
				extra = 1;
				point = lead & 0x1Fu;
			} else if (lead >= 0x80) {
				// A lone continuation byte - the string is broken; skip it.
				++i;
				continue;
			}
			if (i + extra >= a_text.size()) {
				break;
			}
			for (std::size_t k = 1; k <= extra; ++k) {
				point = (point << 6) | (static_cast<unsigned char>(a_text[i + k]) & 0x3Fu);
			}
			out.push_back(point);
			i += extra + 1;
		}
		return out;
	}

	char32_t Text::Lower(char32_t a_point)
	{
		if (a_point >= U'A' && a_point <= U'Z') {
			return a_point + 0x20;
		}
		if (a_point >= 0x0410 && a_point <= 0x042F) {   // Cyrillic A-Ya
			return a_point + 0x20;
		}
		if (a_point >= 0x0400 && a_point <= 0x040F) {   // Cyrillic Ie-Dzhe, Yo among them
			return a_point + 0x50;
		}
		return a_point;
	}

	bool Text::IsSpace(char32_t a_point)
	{
		return a_point == U' ' || (a_point >= 0x09 && a_point <= 0x0D) ||
		       a_point == 0x00A0 || (a_point >= 0x2000 && a_point <= 0x200A) ||
		       a_point == 0x202F || a_point == 0x3000;
	}

	bool Text::IsPunct(char32_t a_point)
	{
		if (a_point < 0x80) {
			return std::ispunct(static_cast<int>(a_point)) != 0;
		}
		// The marks that really do arrive from recognition: guillemets, typographic
		// quotes and dashes, the ellipsis.
		return a_point == 0x00AB || a_point == 0x00BB ||
		       (a_point >= 0x2010 && a_point <= 0x2015) ||
		       (a_point >= 0x2018 && a_point <= 0x201F) ||
		       a_point == 0x2026;
	}

	Text::Normalized Text::Normalize(const std::string& a_text, PairKey* a_pair)
	{
		if (a_pair) {
			*a_pair = {};
		}
		Normalized result;
		auto& out = result.text;
		std::size_t start = 0;
		std::size_t index = 0;
		const auto finishWord = [&]() {
			if (start == out.size()) {
				return;
			}
			const auto token = std::u32string_view(out).substr(start);
			auto word = token;
			if (word.ends_with(U'\u0301')) {  // Optional written stress.
				word.remove_suffix(1);
			}
			if (word == U"не" || word == U"нет") {
				result.negations.emplace_back(index, word == U"не" ? Negation::Ne : Negation::Net);
			}
			if (a_pair && word != U"не") {
				if (!a_pair->words.empty()) {
					a_pair->words += U' ';
				}
				a_pair->words += token;
				if (result.negations.empty()) {
					a_pair->beforeNe += token.size();
				}
			}
			++index;
		};

		for (const auto point : Decode(a_text)) {
			const bool space = IsSpace(point);
			if (space || IsPunct(point)) {
				// Punctuation separates tokens even in "не,закрывай". Keep
				// the usual punctuation folding for the edit distance.
				finishWord();
				if (space && !out.empty() && out.back() != U' ') {
					out.push_back(U' ');
				}
				start = out.size();
			} else {
				out.push_back(Lower(point));
			}
		}
		finishWord();
		while (!out.empty() && out.back() == U' ') {
			out.pop_back();
		}
		return result;
	}

	float Text::Similarity(const Normalized& a_heard, const Normalized& a_declared)
	{
		// A short negation costs very few edits even when it reverses a
		// command. Exclude the candidate before computing score and margin.
		if (a_heard.negations != a_declared.negations) {
			return 0.0f;
		}
		const auto& a_left = a_heard.text;
		const auto& a_right = a_declared.text;
		if (a_left.empty() || a_right.empty()) {
			return 0.0f;
		}
		if (a_left == a_right) {
			return 1.0f;
		}

		const auto distance = static_cast<float>(Distance(a_left, a_right));
		const auto longest = static_cast<float>(std::max(a_left.size(), a_right.size()));
		return std::max(0.0f, 1.0f - distance / longest);
	}

	namespace
	{
		// The position counts letters, excluding spaces. A two-letter
		// slot inside a longer word can be a fused marker. A separate
		// word like "же" in "дверьми же хлопай" cannot be a fusion.
		bool InsideWord(std::u32string_view text, std::size_t position)
		{
			while (!text.empty()) {
				const auto end = text.find(U' ');
				const auto word = text.substr(0, end);
				if (position < word.size()) {
					return word.size() > 2 && position + 1 < word.size();
				}
				if (end == text.npos) {
					break;
				}
				position -= word.size();
				text.remove_prefix(end + 1);
			}
			return false;
		}
	}

	bool Text::AmbiguousNe(const Normalized& a_heard, const Normalized& a_phrase,
		const std::vector<std::size_t>& a_positions)
	{
		// Small can both fuse the marker and split another word in
		// the same pass, as in "Две ремени хвапой". Count letters
		// independently of that one extra boundary.
		if (a_positions.empty() || !a_heard.negations.empty() || !a_phrase.negations.empty() ||
		    a_heard.text.size() <= a_phrase.text.size() || a_heard.text.size() > a_phrase.text.size() + 3) {
			return false;
		}
		auto heard = a_heard.text;
		auto positive = a_phrase.text;
		const auto spaces = std::erase(heard, U' ');
		const auto expected = std::erase(positive, U' ');
		if (spaces < expected || spaces > expected + 1 ||
		    heard.size() <= positive.size() || heard.size() > positive.size() + 2) {
			return false;
		}
		const auto edits = Distance(heard, positive);
		for (const auto position : a_positions) {
			if (spaces > expected && !InsideWord(a_heard.text, position)) {
				continue;
			}
			auto negative = positive;
			negative.insert(position, U"не");
			// The opposite is only a veto. It never competes for a
			// score, changes a margin or supplies a word to the player.
			if (Distance(heard, negative) <= edits) {
				return true;
			}
		}
		return false;
	}

	std::size_t Text::Distance(const std::u32string& a_left, const std::u32string& a_right)
	{
		std::vector<std::size_t> previous(a_right.size() + 1);
		std::vector<std::size_t> current(a_right.size() + 1);
		for (std::size_t j = 0; j <= a_right.size(); ++j) {
			previous[j] = j;
		}

		for (std::size_t i = 1; i <= a_left.size(); ++i) {
			current[0] = i;
			for (std::size_t j = 1; j <= a_right.size(); ++j) {
				const std::size_t cost = (a_left[i - 1] == a_right[j - 1]) ? 0u : 1u;
				current[j] = std::min({ current[j - 1] + 1, previous[j] + 1, previous[j - 1] + cost });
			}
			previous.swap(current);
		}

		return previous[a_right.size()];
	}
}
