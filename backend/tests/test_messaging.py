"""Chat bot routing: greetings, platform questions, data questions through the agent engine.

Reuses the agent-engine test database and fake AI (see test_agent_engine.py).
Run: AGENT_TEST_PG="host=localhost port=5433 user=postgres password=..." python -m pytest tests/test_messaging.py -q
"""
import asyncio
import datetime as dt

import pytest

from tests.test_agent_engine import client, db, env  # noqa: F401  (pytest fixtures + helper)


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def handle_incoming(self, payload):
        from agents.messaging.base_agent import IncomingMessage
        return IncomingMessage("telegram", payload["chat"], "Kalesh Venna", payload["text"])

    async def send_message(self, user_id, text):
        self.sent.append(("msg", text))
        return True

    async def send_report(self, user_id, title, data):
        self.sent.append(("report", title, data))
        return True

    async def send_error(self, user_id, error):
        self.sent.append(("error", error))
        return True


@pytest.fixture(scope="module")
def bot(client, env, monkeypatch_module):  # noqa: F811
    monkeypatch_module.setenv("AIBRIDGE_DEFAULT_CONNECTOR_ID", "c-crm")
    monkeypatch_module.setenv("AIBRIDGE_TIMEZONE", "Asia/Kolkata")
    from agents.messaging.message_router import MessageRouter

    r = MessageRouter()
    r.agents["telegram"] = FakeChannel()
    now = dt.datetime.utcnow()
    db(env, """CREATE TABLE IF NOT EXISTS pipeline_runs (id varchar PRIMARY KEY, run_id varchar, pipeline_id varchar,
               workspace_id varchar, status varchar, started_at timestamp, ended_at timestamp, rows_loaded int,
               log text, created_at timestamp)""")
    db(env, "INSERT INTO pipeline_runs VALUES ('r1','r1','p-cars','w1','success',%s,%s,7148,'ok',%s),"
            "('r2','r2','p-cars','w1','failed',%s,%s,0,%s,%s)",
       now, now, now, now, now, "step 1 ok\nError: relation \"stg_x\" does not exist (contact a@b.com)", now)
    return r


@pytest.fixture(scope="module")
def monkeypatch_module():
    mp = pytest.MonkeyPatch()
    yield mp
    mp.undo()


def say(bot, text, chat="42"):  # noqa: F811
    ch = bot.agents["telegram"]
    ch.sent.clear()
    asyncio.run(bot.handle("telegram", {"chat": chat, "text": text}))
    return ch.sent


def test_greeting_and_help_need_no_sql(bot):
    out = say(bot, "Hi")
    assert len(out) == 1 and out[0][1].startswith("Hi Kalesh")
    assert "/setpipeline" in say(bot, "what can you do")[0][1]


def test_platform_questions_read_run_history(bot):
    text = say(bot, "How many jobs ran today")[0][1]
    assert "2 pipeline run(s) today" in text and "1 succeeded" in text and "1 failed" in text
    assert "7,148 rows" in text
    assert "Times in Asia/Kolkata. Send /timezone" in text  # server default, with a hint
    failed = say(bot, "did any pipeline fail today")[0][1]
    assert "relation" in failed and "a@b.com" not in failed  # error line shown, personal data redacted


def test_each_user_sets_their_own_timezone(bot, env):
    assert "Europe/London" in say(bot, "/timezone London", chat="7")[0][1]
    assert "/timezone Europe/London" in say(bot, "/timezone Londn", chat="8")[0][1]  # suggestion
    assert "+05:30" in say(bot, "/timezone +5:30", chat="8")[0][1]
    text = say(bot, "how many jobs ran today", chat="7")[0][1]
    assert "Times in Europe/London" in text and "/timezone <" not in text
    assert "Your time zone: *Europe/London*" in say(bot, "/timezone", chat="7")[0][1]
    assert db(env, "SELECT timezone FROM messaging_users WHERE user_id='7'") == [("Europe/London",)]
    from agents.messaging import prefs
    prefs._cache.clear()  # a restart: the choice comes back from the database
    assert prefs.effective("telegram", "7")[1] == "Europe/London"


def test_data_question_goes_through_the_data_team(bot):
    out = say(bot, "list our customers")
    kinds = [o[0] for o in out]
    assert kinds[0] == "msg" and out[0][1] == "🔎 …"
    assert ("msg", "**Electric** cars have the highest average price.") in out  # Maya's answer
    report = next(o for o in out if o[0] == "report")
    assert len(report[2]) == 3 and "city" in report[2][0]


def test_allow_list(bot, monkeypatch_module):
    monkeypatch_module.setenv("MESSAGING_ALLOWED_USERS", "42")
    assert "private" in say(bot, "Hi", chat="99")[0][1]
    assert say(bot, "Hi", chat="42")[0][1].startswith("Hi")
    monkeypatch_module.delenv("MESSAGING_ALLOWED_USERS")
