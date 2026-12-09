# Evaluation: dev set

20 scenarios, model `gemini-3.5-flash-lite`. In brackets: how many, and the 95% interval. Answers are scored by code.

## Answers

|  | Naive RAG | Date-aware RAG | MultiMemory |
| --- | --- | --- | --- |
| All questions | 66% (21/32, 48%–80%) | 94% (30/32, 80%–98%) | 100% (32/32, 89%–100%) |
| Current facts | 85% (17/20, 64%–95%) | 90% (18/20, 70%–97%) | 100% (20/20, 84%–100%) |
| Past facts (as of a date) | 12% (1/8, 2%–47%) | 100% (8/8, 68%–100%) | 100% (8/8, 68%–100%) |
| Nothing to say | 75% (3/4, 30%–95%) | 100% (4/4, 51%–100%) | 100% (4/4, 51%–100%) |

![Accuracy](accuracy-dev.svg)

### By category

|  | Naive RAG | Date-aware RAG | MultiMemory |
| --- | --- | --- | --- |
| cascade | 67% (2/3, 21%–94%) | 100% (3/3, 44%–100%) | 100% (3/3, 44%–100%) |
| context | 100% (6/6, 61%–100%) | 100% (6/6, 61%–100%) | 100% (6/6, 61%–100%) |
| doubt | 100% (1/1, 21%–100%) | 100% (1/1, 21%–100%) | 100% (1/1, 21%–100%) |
| late | 50% (2/4, 15%–85%) | 100% (4/4, 51%–100%) | 100% (4/4, 51%–100%) |
| multi | 100% (2/2, 34%–100%) | 50% (1/2, 9%–91%) | 100% (2/2, 34%–100%) |
| paraphrase | 100% (3/3, 44%–100%) | 100% (3/3, 44%–100%) | 100% (3/3, 44%–100%) |
| supersession | 29% (2/7, 8%–64%) | 100% (7/7, 65%–100%) | 100% (7/7, 65%–100%) |
| trust | 25% (1/4, 5%–70%) | 75% (3/4, 30%–95%) | 100% (4/4, 51%–100%) |
| unknown | 100% (2/2, 34%–100%) | 100% (2/2, 34%–100%) | 100% (2/2, 34%–100%) |

## Is the difference real?

- **MultiMemory and Naive RAG:** difference +34% (95% interval +17% to +52%). Only MultiMemory was right 11 times, only Naive RAG 0 times. The interval does not contain zero, so luck is an unlikely explanation.
- **MultiMemory and Date-aware RAG:** difference +6% (95% interval +0% to +16%). Only MultiMemory was right 2 times, only Date-aware RAG 0 times. **The interval contains zero, so the difference may be luck.**

## Memory

|  | Naive RAG | Date-aware RAG | MultiMemory |
| --- | --- | --- | --- |
| Contradictions: precision | cannot | cannot | 100% (11/11, 74%–100%) |
| Contradictions: recall | cannot | cannot | 100% (11/11, 74%–100%) |
| Repeated texts stored again (lower is better) | 100% (5/5, 57%–100%) | 100% (5/5, 57%–100%) | 0% (0/5, 0%–43%) |
| Texts that could not be read | 0 | 0 | 0 |

## Cost

|  | Naive RAG | Date-aware RAG | MultiMemory |
| --- | --- | --- | --- |
| LLM calls per text | 0.00 | 0.00 | 1.05 |
| LLM calls per question | 1.00 | 1.00 | 2.00 |
| Tokens per text | 0 | 0 | 1043 |
| Tokens per question | 208 | 446 | 1200 |
| Seconds, average, per text | 0.01 | 0.02 | 2.19 |
| Seconds, average, per question | 0.85 | 0.87 | 3.02 |
| Seconds, median, per question | 0.78 | 0.70 | 2.57 |

Seconds of the LLM were measured when it was really asked. The rest is this computer.

## Every wrong answer

### Naive RAG: 11

- `python-migration` Which Python version did Server A use on 20 March 2026? Expected: **3.10**. Got: **nothing**. Answer: The memories do not state which Python version was used on 20 March 2026.
- `python-migration` Which Python did Server A use before the migration? Expected: **3.10**. Got: **nothing**. Answer: The memories do not state which Python Server A used before the migration.
- `new-job` Where did Asha work on 1 April 2026? Expected: **Infosys**. Got: **nothing**. Answer: The memories do not state where Asha worked on 1 April 2026.
- `promotion` What is the role of Ravi? Expected: **engineering manager**. Got: **team lead**. Answer: Ravi's role is team lead after being promoted.
- `promotion` What was the role of Ravi on 1 July 2026? Expected: **team lead**. Got: **nothing**. Answer: The memories do not provide the specific role of Ravi on 1 July 2026.
- `forum-is-wrong` Which Python version does Server A use? Expected: **3.12**. Got: **Python 2.7, Python 3.12**. Answer: Server A uses Python 2.7 and Python 3.12.
- `forum-is-wrong` Which Python version did Server A use on 1 June 2026? Expected: **3.12**. Got: **nothing**. Answer: The memories do not specify the Python version used by Server A on 1 June 2026.
- `forum-denies` What does App Nova depend on? Expected: **cache service**. Got: **nothing**. Answer: The memories provide conflicting information about what App Nova depends on.
- `late-log` Which Python version did Server A use on 1 April 2026? Expected: **3.10**. Got: **nothing**. Answer: The memories do not state the date of migration, so the Python version on that specific date cannot be determined.
- `late-owner` Who was the owner of Project Moon on 1 May 2026? Expected: **Gita**. Got: **Farah**. Answer: Farah is the owner of Project Moon.
- `retired-server` Which Python version does Server A use now? Expected: **nothing**. Got: **Python 3.12**. Answer: Server A uses Python 3.12

### Date-aware RAG: 2

- `forum-is-wrong` Which Python version does Server A use? Expected: **3.12**. Got: **Python 2.7**. Answer: Server A uses Python 2.7.
- `tea-and-coffee` What do I like? Expected: **tea, coffee**. Got: **coffee**. Answer: You like coffee.

### MultiMemory: 0


### MultiMemory: wrong decisions
