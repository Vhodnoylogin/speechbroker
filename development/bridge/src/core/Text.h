#pragma once

#include <cstddef>
#include <string>
#include <utility>
#include <vector>

namespace SpeechBroker
{
	// Comparing what was said against a vocabulary. This is a concern of its own
	// and not part of the subscription registry: the registry answers "who is
	// subscribed to what", and the question that lives here is "how close is this
	// to that phrase".
	//
	// Everything is counted in code points, not in bytes. Cyrillic takes two
	// bytes in UTF-8, and per-character work over bytes gives nonsense: the case
	// is not folded at all, and the price of a capital letter depends on which
	// half of the block it sits in.
	class Text
	{
	public:
		// Splitting UTF-8 into code points. A broken byte is skipped, not fatal.
		static std::u32string Decode(const std::string& a_text);

		enum class Negation { Ne, Net };
		struct Normalized
		{
			std::u32string                                 text;
			std::vector<std::pair<std::size_t, Negation>> negations;
		};

		// Registration only. Pair phrases with identical words except for
		// one standalone не. Record its position in the unspaced spelling.
		struct PairKey
		{
			std::u32string words;
			std::size_t    beforeNe{ 0 };
		};

		// Fold once per vocabulary entry, retaining positions of Russian
		// negations before punctuation is discarded.
		static Normalized Normalize(const std::string& a_text, PairKey* a_pair = nullptr);

		static float Similarity(const Normalized& a_left, const Normalized& a_right);
		static bool AmbiguousNe(const Normalized& a_heard, const Normalized& a_phrase,
			const std::vector<std::size_t>& a_positions);

	private:
		static std::size_t Distance(const std::u32string& a_left, const std::u32string& a_right);
		static char32_t Lower(char32_t a_point);
		static bool     IsSpace(char32_t a_point);
		static bool     IsPunct(char32_t a_point);
	};
}
