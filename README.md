# WorkMate

WorkMate is an HR assistant (proof of concept). Employees ask questions in plain language about people, leave and attendance.
It runs on made-up data and has no login.

## Run it

1. For each service, copy its `.env.example` to `.env`. Never commit a `.env` file.
2. In `agentservice/.env`, choose the LLM:
   - Groq: `LLM_PROVIDER=groq` and `GROQ_API_KEY` (`GROQ_MODEL_ID` is optional).
   - Amazon Bedrock: `AWS_BEARER_TOKEN_BEDROCK`, `AWS_REGION` and `BEDROCK_MODEL_ID` (a model the key may use).
3. Run `python run_demo.py`, open http://localhost:5173 and pick a person under "View as".

It needs Python with each service's `requirements.txt` installed, and Node with `npm install` run in `uiservice/`.
Logs are written to `demo-logs/`.

## How a question is answered

    uiservice -> gatewayservice -> agentservice -> mcpservice -> SQLite
                                        |
                                 services/user_service (who may see what, audit log)

- **Common questions** (balances, attendance, headcounts, rankings, percentages, probability) are answered straight
  from the data, without the LLM. See `agentservice/app/agents/shared/instant.py`.
- **Anything else** goes to the LLM, which picks a tool, reads the result and writes the answer. Calculations are
  meant to go through one tool, `analyze_hr_data`.

## Folders

| Folder | What it does |
|---|---|
| `uiservice` | Chat screen (React) |
| `gatewayservice` | Single entry point; passes requests on |
| `agentservice` | Picks the agent, runs it and checks the answer |
| `agentservice/app/agents` | The `employee`, `leave` and `attendance` agents; `shared` holds what they have in common |
| `mcpservice` | HR data tools and calculations |
| `services/user_service` | Access checks, audit log and the "View as" list |
| `services/leave_service`, `services/attendance_service` | Leave and attendance rules used by `user_service` |
| `libs`, `security` | Code shared by the services, including the access rules |
| `tests` | Automated tests |

## Who can see what

| Role | Can see |
|---|---|
| Employee | Their own records |
| Manager, head of department | Their own records and everyone who reports to them, at any level |
| HR, executive | The whole company |

Salary, bank details and other highly confidential fields are never shown to anyone. The agents only read data: they
can't apply for or approve leave, or change attendance.

## Data

- 120 made-up employees in `mcpservice/data/synthetic_hr.db`, using greytHR's field names. The file is created on
  first use, and new days are added automatically.
- People and departments are defined in `libs/synthetic_org.py`. After changing them, rebuild the data: from
  `mcpservice/`, with the project folder on `PYTHONPATH`, run `python -m app.greythr.synthetic --rebuild`.
- With `DEMO_MODE=true` anyone can act as anyone, so never use this mode with real data.

## Docker

The same demo in containers. It needs only Docker and `agentservice/.env` with the LLM settings:

    docker compose up --build

Then open http://localhost:5174. Only this computer can reach it. `docker compose down` stops it. All four Python
services use the one `Dockerfile` in this folder.
