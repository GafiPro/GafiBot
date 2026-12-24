from gafibot.cogs.general import GeneralCog


def test_language_command_has_no_user_selectable_language_option():
    assert GeneralCog.language.parameters == []


def test_translate_command_only_accepts_source_text():
    assert [parameter.name for parameter in GeneralCog.translate.parameters] == ["text"]
