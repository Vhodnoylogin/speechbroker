{
  "datePolicy": "Для исторических целей setOn взята из коммита dateSource и может отличаться от даты поручения. Пустая completedOn означает открытую цель. Пустой список версий означает независимость от игры.",
  "goals": [
    {
      "id": "autotest-voice",
      "goal": "Предоставить Skyrim Autotest локальный модуль распознавания и синтеза русской речи и проверить обмен на WAV.",
      "setOn": "2026-12-26",
      "dateSource": "6f59491",
      "targetGameVersions": [],
      "completedOn": "2026-12-30",
      "evidence": "1a294f0"
    },
    {
      "id": "russian-negation",
      "goal": "Сохранять смысл команд с «не» и без него. При неоднозначном распознавании исключить выполнение противоположной команды.",
      "setOn": "2026-12-28",
      "dateSource": "8122f4b",
      "targetGameVersions": [
        "Skyrim SE 1.7.104",
        "Skyrim VR 1.4.15"
      ],
      "completedOn": ""
    },
    {
      "id": "turbo-cpu",
      "goal": "Сократить задержку Whisper Turbo на CPU в игре и в голосовом модуле Autotest, сохранив точность распознавания отрицаний.",
      "setOn": "2026-12-30",
      "dateSource": "a508aff",
      "targetGameVersions": [
        "Skyrim SE 1.7.104",
        "Skyrim VR 1.4.15"
      ],
      "completedOn": ""
    },
    {
      "id": "preview-game-check",
      "goal": "Проверить архивы Speech Broker 0.1.0 со словарём из 40 фраз на чистых профилях через Launch Queue. Проверить распознавание и выбор мода для каждой реплики в обеих играх.",
      "setOn": "2026-12-30",
      "dateSource": "0f0ca0a",
      "targetGameVersions": [
        "Skyrim SE 1.7.104",
        "Skyrim VR 1.4.15"
      ],
      "completedOn": ""
    }
  ]
}
