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
	constexpr float unit = 1.0f / 32768.0f;
	std::vector<float> quiet(15 * 320, -119 * unit);
	check(!prompt.SoftLead(quiet), "no loud onset");
	quiet.insert(quiet.end(), 320, 120 * unit);
	check(prompt.SoftLead(quiet), "300 ms lead and onset at the threshold");
	quiet.insert(quiet.begin(), 321, -2 * unit);
	check(prompt.SoftLead(quiet), "dither shifted the measurement");
	check(prompt.AlignedStart(quiet) == 0, "dither is not silence");
	check(prompt.AlignedStart({}) == 0 && prompt.AlignedStart(std::vector<float>(321)) == 0,
		"empty or all zero input");
	for (std::size_t shift = 0; shift < 320; ++shift) {
		auto padded = quiet;
		padded.insert(padded.begin(), 320 + shift, 0.0f);
		padded[320 + shift] = -unit;
		const auto skip = prompt.AlignedStart(padded);
		check(prompt.SoftLead(padded), "leading zeros hid soft speech");
		check(skip == shift % 160 && (320 + shift - skip) % 160 == 0,
			"initial sample not aligned to the mel hop");
		check(padded[320 + shift] == -unit, "lost the first nonzero sample");
	}
	check(prompt.AlignedStart({ -0.0f, 0.0f, unit, 0.0f }) == 2, "short zero prefix");
	auto early = quiet;
	early.erase(early.begin() + 321, early.begin() + 641);
	early.resize(16000);
	check(!prompt.SoftLead(early), "digital padding counted as a quiet syllable");
	quiet.resize(32000);
	check(prompt.SoftLead(quiet), "two second boundary");
	quiet.push_back(0.0f);
	check(!prompt.SoftLead(quiet), "long utterance");
	quiet.pop_back();
	check(!prompt.SoftLead(std::vector<float>(16000, 0.0f)), "silence");
	check(prompt.Review(heard, 10ms, 0), "weak fragment with no deadline");
	check(prompt.Review(heard, 10ms, 21), "enough time for another pass");
	check(!prompt.Review(heard, 10ms, 20) && !prompt.Review(heard, 10ms, 1), "deadline");
	check(!prompt.Review({}, 0ms, 0) && !prompt.Review({ heard.front(), heard.front() }, 0ms, 0),
		"unexpected review of silence or multiple fragments");
	for (const float score : { 0.0f, 0.6334f, 0.6666f }) {
		heard.front().score = score;
		check(prompt.Review(heard, 10ms, 21), "weak single fragment");
		check(!prompt.Review(heard, 10ms, 20), "no second decode at the deadline");
	}
	for (const float score : { 2.0f / 3.0f, 0.6725f, 0.6791f, 0.6966f, 0.70f, 0.9f, -1.0f, std::numeric_limits<float>::quiet_NaN() }) {
		heard.front().score = score;
		check(!prompt.Review(heard, 1ms, 0), "strong or invalid score");
	}
	heard.front().score = 0.61f;
	prompt.Set(options, { "  ёжик!", "ёж у ДРАКОНА ", "Я здесь?", "ждать…", "отХоди", "СКИП." });
	check(prompt.First() == "Ёжик! Ёж у ДРАКОНА. Я здесь? Ждать… ОтХоди. СКИП.",
		"Cyrillic case or punctuation");
	prompt.Set(options, { "Готово." });
	check(!prompt.SoftLead(quiet) && prompt.First() == "Готово." && !prompt.Review(heard, 10ms, 0), "identical prompts");
	prompt.Set(options, { "", "" });
	check(prompt.First().empty() && prompt.list.empty() && !prompt.Review(heard, 10ms, 0),
		"vocabulary reset left stale words");

	options.modelId = "whisper-ru";
	prompt.Set(options, input);
	check(!prompt.SoftLead(quiet) && prompt.First() == prompt.list &&
	      !prompt.Review(heard, 1ms, 0), "changed Turbo");
	options.modelId = "whisper-ru-small";
	options.language = "en";
	prompt.Set(options, input);
	check(!prompt.SoftLead(quiet) && prompt.First() == prompt.list &&
	      !prompt.Review(heard, 1ms, 0), "changed unrelated language");
	return errors == 0 ? 0 : 1;
}
