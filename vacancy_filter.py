"""Conservative bilingual rules for employer posts, not candidate profiles.

This is a heuristic classifier, not a guarantee of vacancy relevance.
"""
import re

CANDIDATE = re.compile(
    r'#(?:резюме|ищу_?работу|cv|opentowork|open_to_work|ищу_?проект)\b'
    r'|\bищ(?:у|ем)\s+(?:себе\s+)?(?:работу|стажировку|подработку|проект|заказ)'
    r'|\b(?:я|мы)\s+(?:ищем|в поиске)\s+(?:работы|работу|проектов|заказов)'
    r'|\b(?:looking|searching)\s+for\s+(?:a\s+|an\s+)?(?:job|internship|work|opportunities)\b'
    r'|\b(?:i am|i\x27m|i’m)\s+(?:open to|seeking)\s+(?:work|opportunities|a job)\b'
    r'|\b(?:рассматриваю|рассматриваем)\s+предложения'
    r'|\b(?:my\s+(?:cv|resume)|available\s+for\s+work)\b'
    r'|\bopen\s+to\s+(?:work|opportunities)\b'
    r'|\b(?:делаю|создаю|разрабатываю)\s+(?:сайты|веб[ -]интерфейсы|ботов)\b'
    r'|\b(?:предлагаю|оказываю)\s+(?:услуги|помощь)\b', re.I)
SERVICE = re.compile(r'отклик\s+отправлен|открыла?\s+ваши\s+контакты|подборка\s+каналов|каналы?\s+по\s+поиску\s+работы', re.I)
HIRING = re.compile(
    r'#(?:ваканси[яи]|vacancy|hiring|joboffer|job_offer)\b'
    r'|\bвакансия\s*:'
    r'|\b(?:ищем|нужен|нужна|нужны|требуется|требуются|нанимаем|разыскиваем)\b'
    r'|\bищет\s+(?:(?:senior|middle|junior|lead)\s+)?(?:php|go|golang|python|разработчик|инженер|developer|engineer)'
    r'|\b(?:we(?:\s+are|\x27re)?\s+hiring|we\s+are\s+looking\s+for|we\x27re\s+looking\s+for|join\s+our\s+team|now\s+hiring)\b'
    r'|\b(?:открыта|открыты)\s+(?:вакансия|вакансии|позиция|позиции)\b', re.I)
ROLE = re.compile(r'разработчик|инженер|программист|developer|engineer|architect|аналитик|дизайнер|менеджер|тестировщик|devops|recruiter', re.I)
DETAILS = [re.compile(pattern,re.I) for pattern in (
    r'компания\s*:|company\s*:|о компании|about (?:the )?company',
    r'зарплат|зп\s*:|salary|compensation|\d[\d .,–-]*\s*(?:₽|€|\$|руб)',
    r'требования|обязанности|requirements|responsibilities|you will|what you.ll do',
    r'откликнуться|отклики|связаться\s+с\s+hr|apply\b|send (?:your )?(?:cv|resume)',
    r'формат\s*:|грейд\s*:|занятость|условия\s*:|employment|grade\s*:|benefits',
)]


def is_employer_message(text: str | None) -> bool:
    text=text or ''
    if CANDIDATE.search(text) or SERVICE.search(text):
        return False
    if HIRING.search(text):
        return True
    return bool(ROLE.search(text) and sum(bool(pattern.search(text)) for pattern in DETAILS) >= 2)
