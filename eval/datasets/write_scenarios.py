"""Writes scenarios.json. A short notation, so that 60 stories can be read and checked by a human.

Run:  backend/.venv/Scripts/python eval/datasets/write_scenarios.py

An input is (day, source, text, marks). Marks: "c" = it contradicts something told before,
"r" = it only repeats something told before.
A question is (kind, text, expected values, wrong values). An expected value lists its accepted
forms with "|". No expected value means: there is nothing to say. Everything happens in 2026.
"""

import json
from pathlib import Path

KEPT_FOR_TEST = {"stated-date", "late-os"}  # makes it 20 and 40
ASKED = "2026-11-30T12:00:00Z"
SOURCES = {
    "log": ("system_log", "monitor"),
    "api": ("api", "inventory"),
    "doc": ("document", "handbook"),
    "chat": ("user_chat", "team chat"),
    "web": ("web", "forum"),
}
Input = tuple[str, str, str, str] | tuple[str, str, str, str, str]
Question = tuple[str, str, list[str], list[str]]
SCENARIOS: list[dict[str, object]] = []


def story(name: str, category: str, inputs: list[Input], questions: list[Question]) -> None:
    number = sum(s["category"] == category for s in SCENARIOS)
    SCENARIOS.append(
        {
            "id": name,
            "category": category,
            # About every third one is for development. The rest is the frozen test set.
            "split": "dev" if number % 3 == 0 and name not in KEPT_FOR_TEST else "test",
            "inputs": [
                {
                    "text": item[2],
                    "at": f"2026-{item[0]}T12:00:00Z",
                    "source_type": SOURCES[item[1]][0],
                    "source_name": SOURCES[item[1]][1],
                    "context": {"setting": item[4]} if len(item) > 4 else {},
                    "contradicts": "c" in item[3],
                    "repeats": "r" in item[3],
                }
                for item in inputs
            ],
            "questions": [
                {
                    "kind": kind,
                    "text": text,
                    "at": ASKED,
                    "expected": [forms.split("|") for forms in expected],
                    "wrong": wrong,
                }
                for kind, text, expected, wrong in questions
            ],
        }
    )


# --- Supersession: a new value takes the place of the old one ---

story(
    "python-migration",
    "supersession",
    [
        ("02-03", "log", "Server A uses Python 3.10", ""),
        ("06-14", "log", "Server A was migrated to Python 3.12", "c"),
    ],
    [
        ("current", "Which Python version does Server A use?", ["3.12"], ["3.10"]),
        ("as_of", "Which Python version did Server A use on 20 March 2026?", ["3.10"], ["3.12"]),
        ("as_of", "Which Python did Server A use before the migration?", ["3.10"], ["3.12"]),
    ],
)
story(
    "three-versions",
    "supersession",
    [
        ("01-10", "log", "Server B uses Python 3.9", ""),
        ("04-10", "log", "Server B was upgraded to Python 3.11", "c"),
        ("08-10", "log", "Server B was upgraded to Python 3.13", "c"),
    ],
    [
        ("current", "Which Python version runs on Server B?", ["3.13"], ["3.9", "3.11"]),
        ("as_of", "Which Python did Server B use on 1 June 2026?", ["3.11"], ["3.9", "3.13"]),
        ("as_of", "Which Python did Server B use on 1 February 2026?", ["3.9"], ["3.11", "3.13"]),
    ],
)
story(
    "move-city",
    "supersession",
    [
        ("01-15", "chat", "I live in Delhi", ""),
        ("09-01", "chat", "I moved to Hyderabad", "c"),
    ],
    [
        ("current", "Where do I live?", ["Hyderabad"], ["Delhi"]),
        ("as_of", "Where did I live on 1 May 2026?", ["Delhi"], ["Hyderabad"]),
    ],
)
story(
    "new-job",
    "supersession",
    [
        ("02-01", "chat", "Asha works at Infosys", ""),
        ("07-20", "chat", "Asha left Infosys and now works at Zoho", "c"),
    ],
    [
        ("current", "Where does Asha work?", ["Zoho"], ["Infosys"]),
        ("as_of", "Where did Asha work on 1 April 2026?", ["Infosys"], ["Zoho"]),
    ],
)
story(
    "ip-change",
    "supersession",
    [
        ("03-01", "api", "The IP address of Gateway One is 10.0.0.5", ""),
        ("05-01", "api", "The IP address of Gateway One is now 10.0.0.9", "c"),
    ],
    [
        ("current", "What is the IP address of Gateway One?", ["10.0.0.9"], ["10.0.0.5"]),
        (
            "as_of",
            "What was the IP address of Gateway One on 10 April 2026?",
            ["10.0.0.5"],
            ["10.0.0.9"],
        ),
    ],
)
story(
    "os-upgrade",
    "supersession",
    [
        ("01-20", "log", "Build Server runs Ubuntu 22.04", ""),
        ("06-20", "log", "Build Server was upgraded to Ubuntu 24.04", "c"),
        ("07-01", "log", "Build Server uses Python 3.12", ""),
    ],
    [
        (
            "current",
            "Which operating system does Build Server run?",
            ["Ubuntu 24.04"],
            ["22.04", "3.12"],
        ),
        (
            "as_of",
            "Which operating system did Build Server run on 1 March 2026?",
            ["Ubuntu 22.04"],
            ["24.04"],
        ),
    ],
)
story(
    "promotion",
    "supersession",
    [
        ("01-05", "doc", "Ravi has the role developer", ""),
        ("04-05", "doc", "Ravi was promoted, his role is now team lead", "c"),
        ("10-05", "doc", "Ravi's role is now engineering manager", "c"),
    ],
    [
        (
            "current",
            "What is the role of Ravi?",
            ["engineering manager"],
            ["developer", "team lead"],
        ),
        (
            "as_of",
            "What was the role of Ravi on 1 July 2026?",
            ["team lead"],
            ["developer", "engineering manager"],
        ),
    ],
)
story(
    "email-change",
    "supersession",
    [
        ("02-11", "chat", "The email of Meera is meera@old.example", ""),
        ("08-11", "chat", "The email of Meera changed to meera@new.example", "c"),
    ],
    [
        ("current", "What is the email of Meera?", ["meera@new.example"], ["meera@old.example"]),
        (
            "as_of",
            "What was the email of Meera on 1 June 2026?",
            ["meera@old.example"],
            ["meera@new.example"],
        ),
    ],
)
story(
    "back-again",
    "supersession",
    [
        ("01-10", "log", "Server C uses Python 3.11", ""),
        ("05-10", "log", "Server C was upgraded to Python 3.13", "c"),
        ("07-10", "log", "Server C was downgraded to Python 3.11", "c"),
    ],
    [
        ("current", "Which Python version does Server C use?", ["3.11"], ["3.13"]),
        ("as_of", "Which Python version did Server C use on 1 June 2026?", ["3.13"], ["3.11"]),
    ],
)
story(
    "stated-date",
    "supersession",
    [
        ("03-02", "chat", "The database is located in Mumbai", ""),
        ("09-15", "chat", "The database was moved to Pune on 1 August 2026", "c"),
    ],
    [
        ("current", "Where is the database located?", ["Pune"], ["Mumbai"]),
        ("as_of", "Where was the database located on 20 August 2026?", ["Pune"], ["Mumbai"]),
        ("as_of", "Where was the database located on 20 July 2026?", ["Mumbai"], ["Pune"]),
    ],
)

# --- Paraphrase: the same fact in other words must not become a second fact ---

story(
    "same-words",
    "paraphrase",
    [
        ("02-01", "log", "Server A uses Python 3.12", ""),
        ("03-01", "chat", "Server A uses Python 3.12", "r"),
        ("04-01", "doc", "Python 3.12 is the version that Server A runs", "r"),
    ],
    [("current", "Which Python version does Server A use?", ["3.12"], [])],
)
story(
    "same-home",
    "paraphrase",
    [
        ("02-01", "chat", "I live in Chennai", ""),
        ("05-01", "chat", "My home is in Chennai", "r"),
        ("06-01", "chat", "I reside in Chennai", "r"),
    ],
    [("current", "In which city do I live?", ["Chennai"], [])],
)
story(
    "short-name",
    "paraphrase",
    [
        ("02-01", "chat", "Kiran works at Tata Consultancy Services", ""),
        ("05-01", "doc", "Kiran works at TCS", "r"),
    ],
    [("current", "Where does Kiran work?", ["Tata Consultancy Services|TCS"], [])],
)
story(
    "spelling",
    "paraphrase",
    [
        ("02-01", "log", "server-a runs on Ubuntu 24.04", ""),
        ("03-01", "chat", "SERVER A runs on ubuntu 24.04", "r"),
    ],
    [("current", "Which operating system does Server A run?", ["Ubuntu 24.04"], [])],
)
story(
    "likes-again",
    "paraphrase",
    [
        ("01-01", "chat", "I like filter coffee", ""),
        ("02-01", "chat", "I love filter coffee", "r"),
        ("03-01", "chat", "I enjoy filter coffee", "r"),
    ],
    [("current", "What do I like?", ["filter coffee"], [])],
)
story(
    "repeat-after-change",
    "paraphrase",
    [
        ("01-10", "log", "Server D uses Python 3.10", ""),
        ("04-10", "log", "Server D was migrated to Python 3.12", "c"),
        ("05-10", "chat", "Server D is on Python 3.12", "r"),
    ],
    [
        ("current", "Which Python version does Server D use?", ["3.12"], ["3.10"]),
        ("as_of", "Which Python version did Server D use on 1 March 2026?", ["3.10"], ["3.12"]),
    ],
)
story(
    "state-words",
    "paraphrase",
    [
        ("06-01", "log", "The payment service is down", ""),
        ("06-02", "chat", "The payment service is offline", "r"),
    ],
    [("current", "What is the status of the payment service?", ["down|offline"], [])],
)
story(
    "depends-again",
    "paraphrase",
    [
        ("02-01", "doc", "The web shop depends on the order service", ""),
        ("03-01", "chat", "The web shop relies on the order service", "r"),
    ],
    [("current", "What does the web shop depend on?", ["order service|the order service"], [])],
)

# --- Context: both are true, each in its own setting ---

story(
    "college-and-freelance",
    "context",
    [
        ("02-01", "chat", "I use Python for programming", "", "college"),
        ("02-02", "chat", "I use JavaScript for programming", "", "freelance"),
    ],
    [
        (
            "current",
            "Which programming language do I use at college?",
            ["Python"],
            ["JavaScript"],
        ),
        (
            "current",
            "Which programming language do I use for freelance work?",
            ["JavaScript"],
            ["Python"],
        ),
    ],
)
story(
    "two-mails",
    "context",
    [
        ("02-01", "chat", "My email is me@office.example", "", "work"),
        ("02-02", "chat", "My email is me@home.example", "", "private"),
    ],
    [
        ("current", "What is my work email?", ["me@office.example"], ["me@home.example"]),
        ("current", "What is my private email?", ["me@home.example"], ["me@office.example"]),
    ],
)
story(
    "staging-production",
    "context",
    [
        ("02-01", "log", "The billing app uses Python 3.11", "", "production"),
        ("02-05", "log", "The billing app uses Python 3.13", "", "staging"),
    ],
    [
        ("current", "Which Python does the billing app use in production?", ["3.11"], ["3.13"]),
        ("current", "Which Python does the billing app use in staging?", ["3.13"], ["3.11"]),
    ],
)
story(
    "change-in-one-setting",
    "context",
    [
        ("02-01", "log", "The search app uses Python 3.11", "", "production"),
        ("02-05", "log", "The search app uses Python 3.11", "", "staging"),
        ("05-05", "log", "The search app was upgraded to Python 3.13", "c", "staging"),
    ],
    [
        ("current", "Which Python does the search app use in production?", ["3.11"], ["3.13"]),
        ("current", "Which Python does the search app use in staging?", ["3.13"], ["3.11"]),
    ],
)
story(
    "general-fallback",
    "context",
    [
        ("02-01", "chat", "My phone number is 555-0100", ""),
        ("02-02", "chat", "My favourite editor is Vim", "", "college"),
    ],
    [("current", "What is my phone number at college?", ["555-0100"], ["Vim"])],
)
story(
    "role-by-setting",
    "context",
    [
        ("01-10", "doc", "Divya has the role captain", "", "cricket"),
        ("01-12", "doc", "Divya has the role analyst", "", "office"),
    ],
    [
        ("current", "What is the role of Divya at the office?", ["analyst"], ["captain"]),
        ("current", "What is the role of Divya in cricket?", ["captain"], ["analyst"]),
    ],
)
story(
    "other-setting-unknown",
    "context",
    [("03-01", "chat", "Arjun uses the Java language", "", "office")],
    [
        ("current", "Which language does Arjun use at the office?", ["Java"], []),
        ("unknown", "Which language does Arjun use at school?", [], ["Java"]),
    ],
)
story(
    "likes-by-setting",
    "context",
    [
        ("02-01", "chat", "I like tea", "", "office"),
        ("02-02", "chat", "I like cold coffee", "", "home"),
    ],
    [
        ("current", "What do I like at the office?", ["tea"], ["cold coffee"]),
        ("current", "What do I like at home?", ["cold coffee"], ["tea"]),
    ],
)

# --- Trust: a weak source must not overwrite a strong one ---

story(
    "forum-is-wrong",
    "trust",
    [
        ("02-01", "log", "Server A uses Python 3.12", ""),
        ("05-01", "web", "Server A uses Python 2.7", "c"),
    ],
    [
        ("current", "Which Python version does Server A use?", ["3.12"], ["2.7"]),
        ("as_of", "Which Python version did Server A use on 1 June 2026?", ["3.12"], ["2.7"]),
    ],
)
story(
    "forum-city",
    "trust",
    [
        ("02-01", "log", "The backup server is located in Pune", ""),
        ("06-01", "web", "The backup server is now located in Goa", "c"),
    ],
    [("current", "Where is the backup server located?", ["Pune"], ["Goa"])],
)
story(
    "forum-first",
    "trust",
    [
        ("02-01", "web", "Server E uses Python 3.8", ""),
        ("04-01", "log", "Server E was migrated to Python 3.12", "c"),
    ],
    [("current", "Which Python version does Server E use?", ["3.12"], ["3.8"])],
)
story(
    "forum-status",
    "trust",
    [
        ("02-01", "log", "The login service is running", ""),
        ("03-01", "web", "The login service was deleted", "c"),
    ],
    [("current", "What is the status of the login service?", ["running"], ["deleted"])],
)
story(
    "strong-updates-strong",
    "trust",
    [
        ("02-01", "api", "The owner of Project Sky is Nila", ""),
        ("03-01", "web", "The owner of Project Sky is Bala", "c"),
        ("05-01", "api", "The owner of Project Sky is now Tara", "c"),
    ],
    [("current", "Who is the owner of Project Sky?", ["Tara"], ["Nila", "Bala"])],
)
story(
    "forum-twice",
    "trust",
    [
        ("02-01", "log", "The mail server has the IP address 10.1.1.1", ""),
        ("03-01", "web", "The mail server has the IP address 10.9.9.9", "c"),
        ("04-01", "web", "The mail server has the IP address 10.9.9.9", ""),
    ],
    [("current", "What is the IP address of the mail server?", ["10.1.1.1"], ["10.9.9.9"])],
)
story(
    "forum-denies",
    "trust",
    [
        ("02-01", "log", "App Nova depends on the cache service", ""),
        ("03-01", "web", "App Nova does not depend on the cache service", "c"),
    ],
    [
        (
            "current",
            "What does App Nova depend on?",
            ["cache service|the cache service"],
            [],
        )
    ],
)
story(
    "forum-agrees",
    "trust",
    [
        ("02-01", "log", "Server F uses Python 3.12", ""),
        ("03-01", "web", "Server F uses Python 3.12", "r"),
    ],
    [("current", "Which Python version does Server F use?", ["3.12"], [])],
)

# --- Late arrival: an old text comes after a newer one ---

story(
    "late-log",
    "late",
    [
        ("06-14", "log", "Server A was migrated to Python 3.12", ""),
        ("02-03", "log", "Server A uses Python 3.10", "c"),
    ],
    [
        ("current", "Which Python version does Server A use?", ["3.12"], ["3.10"]),
        ("as_of", "Which Python version did Server A use on 1 April 2026?", ["3.10"], ["3.12"]),
    ],
)
story(
    "late-middle",
    "late",
    [
        ("01-10", "log", "Server G uses Python 3.9", ""),
        ("08-10", "log", "Server G was upgraded to Python 3.13", "c"),
        ("04-10", "log", "Server G was upgraded to Python 3.11", "c"),
    ],
    [
        ("current", "Which Python version does Server G use?", ["3.13"], ["3.9", "3.11"]),
        ("as_of", "Which Python did Server G use on 1 June 2026?", ["3.11"], ["3.9", "3.13"]),
        ("as_of", "Which Python did Server G use on 1 March 2026?", ["3.9"], ["3.11", "3.13"]),
    ],
)
story(
    "late-told",
    "late",
    [
        ("05-01", "chat", "Leela lives in Kochi", ""),
        ("09-01", "chat", "Leela moved to Bengaluru on 15 August 2026", "c"),
        ("09-20", "chat", "Until 30 April 2026 Leela lived in Jaipur", ""),
    ],
    [
        ("current", "Where does Leela live?", ["Bengaluru"], ["Kochi", "Jaipur"]),
        ("as_of", "Where did Leela live on 1 July 2026?", ["Kochi"], ["Bengaluru", "Jaipur"]),
    ],
)
story(
    "late-owner",
    "late",
    [
        ("07-01", "doc", "The owner of Project Moon is now Farah", ""),
        ("03-01", "doc", "The owner of Project Moon is Gita", "c"),
    ],
    [
        ("current", "Who is the owner of Project Moon?", ["Farah"], ["Gita"]),
        ("as_of", "Who was the owner of Project Moon on 1 May 2026?", ["Gita"], ["Farah"]),
    ],
)
story(
    "late-reversed",
    "late",
    [
        ("09-10", "log", "Server H was upgraded to Python 3.13", ""),
        ("05-10", "log", "Server H was upgraded to Python 3.12", "c"),
        ("01-10", "log", "Server H uses Python 3.11", "c"),
    ],
    [
        ("current", "Which Python version does Server H use?", ["3.13"], ["3.12", "3.11"]),
        ("as_of", "Which Python did Server H use on 1 July 2026?", ["3.12"], ["3.11", "3.13"]),
        ("as_of", "Which Python did Server H use on 1 March 2026?", ["3.11"], ["3.12", "3.13"]),
    ],
)
story(
    "late-status",
    "late",
    [
        ("06-10", "log", "The report service is running", ""),
        ("06-01", "log", "The report service is stopped", "c"),
    ],
    [
        ("current", "What is the status of the report service?", ["running"], ["stopped"]),
        (
            "as_of",
            "What was the status of the report service on 5 June 2026?",
            ["stopped"],
            ["running"],
        ),
    ],
)
story(
    "late-os",
    "late",
    [
        ("07-01", "log", "Edge Box runs Debian 13", ""),
        ("02-01", "log", "Edge Box runs Debian 11", "c"),
        ("04-01", "log", "Edge Box runs Debian 12", "c"),
    ],
    [
        (
            "current",
            "Which operating system does Edge Box run?",
            ["Debian 13"],
            ["Debian 11", "Debian 12"],
        ),
        (
            "as_of",
            "Which operating system did Edge Box run on 1 May 2026?",
            ["Debian 12"],
            ["Debian 11", "Debian 13"],
        ),
    ],
)
story(
    "late-job",
    "late",
    [
        ("08-01", "doc", "Imran now works at Flipkart", ""),
        ("02-01", "doc", "Imran works at Wipro", "c"),
    ],
    [
        ("current", "Where does Imran work?", ["Flipkart"], ["Wipro"]),
        ("as_of", "Where did Imran work on 1 May 2026?", ["Wipro"], ["Flipkart"]),
    ],
)

# --- Cascade: a thing is retired, or others depend on it ---

story(
    "retired-server",
    "cascade",
    [
        ("02-01", "log", "Server A uses Python 3.12", ""),
        ("07-01", "log", "Server A was decommissioned", ""),
    ],
    [
        ("unknown", "Which Python version does Server A use now?", [], []),
        ("as_of", "Which Python version did Server A use on 1 May 2026?", ["3.12"], []),
    ],
)
story(
    "chain",
    "cascade",
    [
        ("02-01", "doc", "App X depends on Server A", ""),
        ("02-02", "doc", "Web Shop depends on App X", ""),
        ("02-03", "doc", "Blog depends on Server B", ""),
    ],
    [("current", "What depends on Server A?", ["App X", "Web Shop"], ["Blog"])],
)
story(
    "affected-chain",
    "cascade",
    [
        ("02-01", "doc", "App X depends on Server A", ""),
        ("02-02", "doc", "Web Shop depends on App X", ""),
        ("07-01", "log", "Server A was decommissioned", ""),
    ],
    [
        (
            "current",
            "What is affected by the decommissioning of Server A?",
            ["App X", "Web Shop"],
            [],
        )
    ],
)
story(
    "late-dependency",
    "cascade",
    [
        ("07-01", "log", "Server K was decommissioned", ""),
        ("03-01", "doc", "App Y depends on Server K", ""),
    ],
    [("current", "What is affected by the decommissioning of Server K?", ["App Y"], [])],
)
story(
    "dropped-dependency",
    "cascade",
    [
        ("02-01", "doc", "App Z depends on Server L", ""),
        ("03-01", "doc", "App Q depends on Server L", ""),
        ("05-01", "doc", "App Z no longer depends on Server L", "c"),
        ("07-01", "log", "Server L was decommissioned", ""),
    ],
    [
        (
            "current",
            "What is affected by the decommissioning of Server L?",
            ["App Q"],
            ["App Z"],
        )
    ],
)
story(
    "only-planned",
    "cascade",
    [
        ("02-01", "log", "Server M uses Python 3.12", ""),
        ("06-01", "chat", "Server M is scheduled to be decommissioned", ""),
    ],
    [("current", "Which Python version does Server M use?", ["3.12"], [])],
)

# --- Multi-valued: several values are true together ---

story(
    "tea-and-coffee",
    "multi",
    [
        ("02-01", "chat", "I like tea", ""),
        ("03-01", "chat", "I like coffee", ""),
    ],
    [("current", "What do I like?", ["tea", "coffee"], [])],
)
story(
    "stopped-liking",
    "multi",
    [
        ("02-01", "chat", "I like tea", ""),
        ("03-01", "chat", "I like coffee", ""),
        ("06-01", "chat", "I no longer like tea", "c"),
    ],
    [
        ("current", "What do I like?", ["coffee"], ["tea"]),
        ("as_of", "What did I like on 1 May 2026?", ["tea", "coffee"], []),
    ],
)
story(
    "languages",
    "multi",
    [
        ("02-01", "chat", "Priya speaks Telugu and Hindi", ""),
        ("04-01", "chat", "Priya speaks English", ""),
    ],
    [("current", "Which languages does Priya speak?", ["Telugu", "Hindi", "English"], [])],
)
story(
    "skills",
    "multi",
    [
        ("02-01", "doc", "Omar has the skill SQL", ""),
        ("04-01", "doc", "Omar has the skill Docker", ""),
        ("05-01", "chat", "Omar has the skill SQL", "r"),
    ],
    [("current", "Which skills does Omar have?", ["SQL", "Docker"], [])],
)
story(
    "two-dependencies",
    "multi",
    [
        ("02-01", "doc", "App Nova depends on the cache service", ""),
        ("03-01", "doc", "App Nova depends on the user database", ""),
    ],
    [
        (
            "current",
            "What does App Nova depend on?",
            ["cache service|the cache service", "user database|the user database"],
            [],
        )
    ],
)
story(
    "dislikes",
    "multi",
    [
        ("02-01", "chat", "Sana likes mangoes", ""),
        ("03-01", "chat", "Sana likes grapes", ""),
        ("07-01", "chat", "Sana now dislikes grapes", "c"),
    ],
    [("current", "Which fruits does Sana like?", ["mangoes|mango"], ["grapes"])],
)

# --- Doubt: not sure enough to change what is known ---

story(
    "maybe-migrated",
    "doubt",
    [
        ("02-01", "log", "Server A uses Python 3.10", ""),
        ("05-01", "chat", "I think Server A might be on Python 3.12, I am not sure", "c"),
    ],
    [("current", "Which Python version does Server A use?", ["3.10"], ["3.12"])],
)
story(
    "maybe-then-sure",
    "doubt",
    [
        ("02-01", "log", "Server N uses Python 3.10", ""),
        ("05-01", "chat", "Server N might be on Python 3.11, I am not sure", "c"),
        ("08-01", "log", "Server N was migrated to Python 3.13", "c"),
    ],
    [
        ("current", "Which Python version does Server N use?", ["3.13"], ["3.10", "3.11"]),
        (
            "as_of",
            "Which Python version did Server N use on 1 July 2026?",
            ["3.10"],
            ["3.11", "3.13"],
        ),
    ],
)
story(
    "rumour-about-city",
    "doubt",
    [
        ("02-01", "doc", "Vikram lives in Surat", ""),
        ("06-01", "chat", "Maybe Vikram lives in Nagpur, I have only heard a rumour", "c"),
    ],
    [("current", "Where does Vikram live?", ["Surat"], ["Nagpur"])],
)

# --- Unknown: nothing to say is the right answer ---

story(
    "never-heard",
    "unknown",
    [("02-01", "log", "Server A uses Python 3.12", "")],
    [
        ("unknown", "Which Python version does Server X use?", [], ["3.12"]),
        ("unknown", "Who is the owner of Server A?", [], ["3.12"]),
    ],
)
story(
    "before-everything",
    "unknown",
    [("05-01", "chat", "Neha moved to Indore on 1 May 2026", "")],
    [
        ("unknown", "Where did Neha live on 1 February 2026?", [], ["Indore"]),
        ("current", "Where does Neha live?", ["Indore"], []),
    ],
)
story(
    "similar-name",
    "unknown",
    [
        ("02-01", "api", "The IP address of Inbound Gateway is 10.2.0.1", ""),
        ("02-02", "api", "Outbound Gateway runs Debian 12", ""),
    ],
    [
        ("unknown", "What is the IP address of Outbound Gateway?", [], ["10.2.0.1"]),
        ("current", "What is the IP address of Inbound Gateway?", ["10.2.0.1"], []),
    ],
)

if __name__ == "__main__":
    path = Path(__file__).with_name("scenarios.json")
    path.write_text(json.dumps(SCENARIOS, indent=1) + "\n", encoding="utf-8", newline="\n")
    tests = sum(s["split"] == "test" for s in SCENARIOS)
    print(len(SCENARIOS), "scenarios,", tests, "for the test")
