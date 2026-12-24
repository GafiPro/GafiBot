from gafibot.cogs.general import GeneralCog


def test_language_command_has_no_user_selectable_language_option():
    assert GeneralCog.language.parameters == []


def test_translate_command_only_accepts_source_text():
    assert [parameter.name for parameter in GeneralCog.translate.parameters] == ["text"]


def test_personality_choices_are_english():
    choices = GeneralCog.personality.parameters[0].choices
    assert [choice.name for choice in choices] == [
        "Default",
        "Professional",
        "Casual",
        "Light humour",
        "Technical",
        "Concise",
        "Teacher",
    ]
