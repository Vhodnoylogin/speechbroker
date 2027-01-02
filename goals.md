{
  "datePolicy": "Для исторических целей setOn взята из коммита dateSource и может отличаться от даты поручения. Пустая completedOn означает открытую цель. Пустой список версий означает независимость от игры.",
  "goals": [
    {
      "id": "skse-native-voice",
      "goal": "Перенести голосовую систему на C++ с точкой входа через SKSE DLL без Python и EXE в пользовательской поставке.",
      "setOn": "2027-01-02",
      "dateSource": "Поручение владельца",
      "targetGameVersions": ["Skyrim SE 1.7.104", "Skyrim VR 1.4.15"],
      "completedOn": "",
      "acceptance": [
        "Распознавание и синтез работают внутри игры без запуска помощников и установки Python.",
        "Autotest обращается к библиотеке без блокировки игрового потока. Проверены согласованные операции, ошибки, отмена, защита от эха и конкуренции за устройства.",
        "Проверены состав пользовательских архивов, чистые установки SE и VR, точность отрицаний и задержки относительно прежней реализации."
      ]
    },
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
    },
    {
      "id": "nexus-dp-opt-in",
      "goal": "Подготовить Speech Broker и страницу Nexus Mods 206530 к участию в Donation Points (Opt In).",
      "setOn": "2026-12-31",
      "dateSource": "Поручение владельца",
      "targetGameVersions": [
        "Skyrim SE 1.7.104",
        "Skyrim VR 1.4.15"
      ],
      "completedOn": "",
      "acceptance": [
        "Проверить права на распространение каждого компонента и материалов страницы, включая обложку и веса Whisper. Для сторонних материалов подтвердить коммерческое использование или явное разрешение на DP. Заменить или исключить материалы без необходимых прав.",
        "Сверить лицензии, авторство, исключения CommonLibSSE NG и соответствие Native Source поставляемым DLL. Проверить описание, разрешения и раскрытие использования ИИ по правилам на дату выпуска.",
        "После preview-game-check сверить файлы черновика с проверенным комплектом по SHA-256, включая SDK и внешний Voice Worker. Устранить расхождения и актуализировать инструкции.",
        "После отдельно разрешённой публикации проверить доступность Speech Broker в Mod Rewards и устранить возможные ограничения. Само включение Opt In требует отдельного решения владельца."
      ],
      "sources": [
        "https://help.nexusmods.com/article/68-donation-points-system-terms-of-service",
        "https://help.nexusmods.com/article/28-file-submission-guidelines",
        "https://help.nexusmods.com/article/180-ai-policy-changes-2026"
      ]
    }
  ]
}
