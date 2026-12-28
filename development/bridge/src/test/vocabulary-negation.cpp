#include "bus/SubscriptionRegistry.h"

#include <cstdio>
#include <string>

int main()
{
	auto& registry = SpeechBroker::SubscriptionRegistry::Get();
	const std::string ns = "Commands";
	registry.Subscribe(ns, { "world" });

	int failures = 0;
	const auto check = [&](const std::string& text, const std::string& phrase,
		                   float low, float high) {
		const auto match = registry.Match(ns, text);
		const auto listeners = registry.Audience("world", text);
		const bool audience = phrase.empty() ? listeners.empty() :
			listeners.size() == 1 && listeners[0].ns == ns &&
			listeners[0].match.phrase == phrase && listeners[0].match.score == match.score;
		if (!audience || match.phrase != phrase || match.score < low || match.score > high ||
		    match.margin != match.score) {
			std::fprintf(stderr, "'%s' matched '%s' (%.3f, margin %.3f, audience %zu), expected '%s'\n",
				text.c_str(), match.phrase.c_str(), match.score, match.margin, listeners.size(), phrase.c_str());
			++failures;
		}
	};

	registry.SetVocabulary(ns, { "закрой дверь" });
	for (const auto* text : { "Не закрой дверь.", "Не закрывай дверь!", "не закрывает дверь.",
			 "НЕ,закрой дверь", "«НЕ»—закрой дверь", "Нет,закрой дверь", "нет закрой дверь",
			 "Ты не закрой дверь.", "Закрой дверь,не уходи", "Закрой дверь НЕ",
			 "не\u00a0закрой дверь", "не\u202fзакрой дверь", "не\u0301 закрой дверь" }) {
		check(text, "", 0.0f, 0.0f);
	}
	check("ЗАКРОЙ ДВЕРЬ!", "закрой дверь", 1.0f, 1.0f);
	check("Закрой двер.", "закрой дверь", 0.91f, 0.92f);
	for (const auto* text : { "Мне закрой дверь", "Небо закрой дверь", "Нету закрой дверь",
			 "Закрой дверь мне", "Недалеко закрой дверь" }) {
		check(text, "закрой дверь", 0.50f, 0.99f);
	}

	registry.SetVocabulary(ns, { "не закрывай дверь" });
	check("Закрывай дверь.", "", 0.0f, 0.0f);
	check("Нет, закрывай дверь.", "", 0.0f, 0.0f);
	check("Закрывай не дверь.", "", 0.0f, 0.0f);
	check("Не закрывай не дверь.", "", 0.0f, 0.0f);
	check("Не закрывай двер.", "не закрывай дверь", 0.93f, 0.95f);

	// Opposite commands must not reduce the winning margin.
	registry.SetVocabulary(ns, { "Закрывай дверь", "Не закрывай дверь" });
	check("не закрывай дверь.", "Не закрывай дверь", 1.0f, 1.0f);
	check("закрывай дверь!", "Закрывай дверь", 1.0f, 1.0f);
	registry.SetVocabulary(ns, { "Дверьми не хлопай" });
	check("Дверьми НЕ хлопай!", "Дверьми не хлопай", 1.0f, 1.0f);
	check("Дверьми хлопай!", "", 0.0f, 0.0f);

	// Keep the pre-existing folding of punctuation outside Russian negations.
	registry.SetVocabulary(ns, { "don't re-enter" });
	check("Dont reenter", "don't re-enter", 1.0f, 1.0f);
	return failures == 0 ? 0 : 1;
}
