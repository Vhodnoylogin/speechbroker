#include "VocabularyPrompt.h"

#include <cstdio>
#include <limits>

int main()
{
	using namespace std::chrono_literals;
	using namespace WhisperRu::Child;
	int errors = 0;
	const auto check = [&](bool ok, const char* what) {
		if (!ok) {
			std::fprintf(stderr, "Prompt: %s\n", what);
			++errors;
		}
	};

	Recogniser::Options options;
	options.modelId = "whisper-ru-small";
	options.language = "ru";
	VocabularyPrompt prompt;
	std::vector<Piece> heard(1);
	heard.front().score = 0.61f;
	const std::vector<std::string> input{ "", "закрой дверь", "проверка связи", "", "что вокруг" };
	prompt.Set(options, input);
	check(prompt.list == "закрой дверь, проверка связи, что вокруг", "changed original phrases");
	check(prompt.First() == "Закрой дверь. Проверка связи. Что вокруг.", "sentence punctuation");
	check(prompt.Review(heard, 10ms, 0), "weak fragment with no deadline");
	check(prompt.Review(heard, 10ms, 21), "enough time for another pass");
	check(!prompt.Review(heard, 10ms, 20) && !prompt.Review(heard, 10ms, 1), "deadline");
	check(!prompt.Review({}, 0ms, 0) && !prompt.Review({ heard.front(), heard.front() }, 0ms, 0),
		"unexpected review of silence or multiple fragments");
	for (const float score : { 2.0f / 3.0f, 0.6725f, 0.6791f, 0.6999f }) {
		heard.front().score = score;
		check(prompt.Review(heard, 10ms, 21), "short command near a capture block boundary");
		check(!prompt.Review(heard, 10ms, 20), "no second decode at the deadline");
	}
	for (const float score : { 0.70f, 0.9f, -1.0f, std::numeric_limits<float>::quiet_NaN() }) {
		heard.front().score = score;
		check(!prompt.Review(heard, 1ms, 0), "strong or invalid score");
	}
	heard.front().score = 0.61f;
	prompt.Set(options, { "  ёжик!", "ёж у ДРАКОНА ", "Я здесь?", "ждать…", "отХоди", "СКИП." });
	check(prompt.First() == "Ёжик! Ёж у ДРАКОНА. Я здесь? Ждать… ОтХоди. СКИП.",
		"Cyrillic case or punctuation");
	prompt.Set(options, { "Готово." });
	check(prompt.First() == "Готово." && !prompt.Review(heard, 10ms, 0), "identical prompts");
	prompt.Set(options, { "", "" });
	check(prompt.First().empty() && prompt.list.empty() && !prompt.Review(heard, 10ms, 0),
		"vocabulary reset left stale words");

	options.modelId = "whisper-ru";
	prompt.Set(options, input);
	check(prompt.First() == prompt.list && !prompt.Review(heard, 1ms, 0), "changed Turbo");
	options.modelId = "whisper-ru-small";
	options.language = "en";
	prompt.Set(options, input);
	check(prompt.First() == prompt.list && !prompt.Review(heard, 1ms, 0), "changed unrelated language");
	return errors == 0 ? 0 : 1;
}
