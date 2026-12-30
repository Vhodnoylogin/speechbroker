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
		const auto first = prompt.Select(padded);
		check(first.text == prompt.list && first.skip == skip && !first.allowReview,
			"Small must keep the quiet list and align the first hop");
		check(skip == shift % 160 && (320 + shift - skip) % 160 == 0,
			"initial sample not aligned to the mel hop");
		check(padded[320 + shift] == -unit, "lost the first nonzero sample");
	}
	check(prompt.AlignedStart({ -0.0f, 0.0f, unit, 0.0f }) == 2, "short zero prefix");
	auto early = quiet;
	early.erase(early.begin() + 321, early.begin() + 641);
	early.resize(16000);
	check(!prompt.SoftLead(early), "digital padding counted as a quiet syllable");
	check(prompt.Select(early).text == prompt.sentences && prompt.Select(early).allowReview,
		"Small lost its standard sentence pass");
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

	options.modelId = "whisper-ru-turbo";
	options.device = "cpu";
	check(options.InferenceThreads(0) == 4 && options.InferenceThreads(1) == 1 &&
	      options.InferenceThreads(8) == 8 && options.InferenceThreads(16) == 8 &&
	      options.InferenceThreads(24) == 12 && options.InferenceThreads(32) == 16 &&
	      options.InferenceThreads(128) == 16, "Turbo CPU automatic thread cap");
	options.threads = 3;
	check(options.InferenceThreads(32) == 3, "explicit CPU thread count");
	options.threads = 0;
	options.device = "cuda";
	check(options.InferenceThreads(32) == 8, "GPU thread cap");
	options.device = "cpu";
	options.modelId = "whisper-ru-small";
	check(options.InferenceThreads(32) == 8, "Small thread cap");
	options.modelId = "whisper-ru-turbo";
	prompt.Set(options, input);
	const auto original = prompt.list;
	const std::vector<std::string> pair{ "пока иди за мной", "", "пока не иди за мной", "дай мне этот меч" };
	prompt.Set(options, pair);
	std::vector<float> gated(10240, 0.0f);
	gated.insert(gated.end(), 6400, 240 * unit);
	const auto choice = prompt.Select(gated);
	check(choice.text == "пока не иди за мной... пока иди за мной... дай мне этот меч..." &&
	      choice.skip == 0 && !choice.allowReview, "equal alternatives must retain their original order and clock");
	gated.front() = unit;
	check(prompt.Select(gated).text == choice.text && prompt.Select(gated).skip == 0, "dither changed the selection");
	auto noisy = gated;
	std::fill_n(noisy.begin(), 10240, 12 * unit);
	check(prompt.SoftLead(noisy) && prompt.Select(noisy).text == choice.text && prompt.Select(noisy).skip == 0,
		"background noise must not reopen the alternatives or remove samples");
	check(prompt.Select(quiet).text == choice.text, "retain closed alternatives on a quiet onset");
	prompt.Set(options, { " ИМЯ! ", " ", "стой", "где ты? ", "жди…" });
	check(prompt.First() == "где ты? ИМЯ! стой... жди…", "keep case and punctuation in the CPU vocabulary");
	prompt.Set(options, { "бери", "не бери", "стой", " ", "не стой" });
	check(prompt.First() == "не бери... не стой... бери... стой...", "count only usable hints");
	std::vector<std::string> many{ "бери", "не бери", "стой", "не стой", "спеши", "не спеши",
		"иди", "стреляй", "жди", "прыгай", "молчи", "рискуй", " " };
	prompt.Set(options, many);
	check(prompt.First().ends_with("молчи... рискуй..."), "keep pauses through twelve nonempty hints");
	many.emplace_back("не рискуй");
	prompt.Set(options, many);
	check(prompt.First() == "не бери, не стой, не спеши, не рискуй, бери, стой, спеши, иди, стреляй, жди, прыгай, молчи, рискуй." &&
	      prompt.Select(quiet).text == prompt.First() && prompt.Select(noisy).text == prompt.First(),
		"larger vocabularies need one closed list for all onsets");
	many.insert(many.end(), { "один!", "два,", "три;", "четыре:", "пять?" });
	prompt.Set(options, many);
	check(prompt.First().ends_with("рискуй, один! два, три; четыре: пять?"), "never double the caller's punctuation");
	prompt.Set(options, { "Слово" });
	check(prompt.First() == "Слово", "single hint or stale alternatives");
	options.device = "cuda";
	prompt.Set(options, input);
	check(prompt.First() == original, "keep GPU behavior");
	auto padded = quiet;
	padded.resize(29000);
	padded.insert(padded.begin(), 117, 0.0f);
	const auto turbo = prompt.Select(padded);
	check(turbo.text == "закрой дверь, проверка связи, что вокруг." && turbo.skip == 117 &&
	      !turbo.allowReview && !prompt.Review(heard, 1ms, 0), "Turbo needs a closed list on the original clock");
	check(prompt.Select(quiet).text == original + "." && prompt.list == original, "changed the original list");
	check(prompt.Select(early).text == original && prompt.Select({}).text == original &&
	      prompt.Select(std::vector<float>(16000)).text == original, "changed ordinary or silent Turbo input");
	auto boundary = quiet;
	boundary.insert(boundary.begin(), 5120, 0.0f);
	for (std::size_t shift = 0; shift < 320; ++shift) {
		const auto selection = prompt.Select(boundary);
		check(selection.skip == 5120 + shift && boundary[selection.skip] == -2 * unit &&
		      selection.text == original + "." && !selection.allowReview,
			"Turbo changed the two second boundary or skipped nonzero samples");
		boundary.insert(boundary.begin(), 0.0f);
	}
	boundary.push_back(unit);
	check(prompt.Select(boundary).text == original && prompt.Select(boundary).skip == 0,
		"changed a long utterance");
	check(prompt.Select(std::vector<float>(32000, 0.0f)).skip == 0, "Turbo skipped an entire silent input");
	prompt.Set(options, { "Тихо", "ещё ИМЯ  " });
	check(prompt.Select(quiet).text == "Тихо, ещё ИМЯ.  ", "changed case, order or spacing");
	for (const char* phrase : { "готов.", "стой!", "здесь?", "жди…  " }) {
		prompt.Set(options, { phrase });
		check(prompt.Select(padded).text == phrase && prompt.Select(padded).skip == 117,
			"changed the punctuation of a closed list");
	}
	for (const char* phrase : { "раз,", "два:", "три;", "", " \t" }) {
		prompt.Set(options, { phrase });
		check(prompt.Select(quiet).text == phrase && prompt.Select(padded).skip == 0,
			"added punctuation to an empty or punctuated list");
	}
	prompt.Set(options, input);
	prompt.Set(options, {});
	check(prompt.Select(quiet).text.empty() && !prompt.SoftLead(quiet), "Turbo retained a stale prompt");
	options.language = "en";
	prompt.Set(options, input);
	check(!prompt.SoftLead(quiet) && prompt.Select(quiet).text == original, "changed non-Russian Turbo");
	options.language = "ru";
	options.modelId = "whisper-ru";
	prompt.Set(options, input);
	check(!prompt.SoftLead(quiet) && prompt.First() == prompt.list &&
	      !prompt.Review(heard, 1ms, 0), "changed an unrelated model");
	options.modelId = "whisper-ru-small";
	options.language = "en";
	prompt.Set(options, input);
	check(!prompt.SoftLead(quiet) && prompt.First() == prompt.list &&
	      !prompt.Review(heard, 1ms, 0), "changed unrelated language");
	return errors == 0 ? 0 : 1;
}
