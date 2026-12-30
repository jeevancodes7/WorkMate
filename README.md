<div align="center">

# WorkMate

**An AI assistant for everyday HR questions**

Ask about people, leave and attendance in plain language, and get a clear answer based on the data.

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langchain&logoColor=white)
![React](https://img.shields.io/badge/React-18-20232A?logo=react&logoColor=61DAFB)
![Status](https://img.shields.io/badge/status-proof_of_concept-7C7CF0)
![License](https://img.shields.io/badge/license-MIT-green)

<img src="docs/workmate-chat.png" alt="WorkMate answering questions about casual leave and attendance" width="860">

</div>

## Overview

Simple HR questions such as "How much leave do I have left?" often mean searching a portal or waiting for a reply from
HR. WorkMate answers them in a chat window.

It works out what is being asked, checks what the person is allowed to see, reads the HR data and replies in plain
language. It can also calculate: totals, averages, percentages, rankings and probabilities.

> **Proof of concept.** WorkMate runs on made-up data for 120 employees and has no login. Don't use it with real
> employee data as it is.

## Highlights

- **Fast answers.** Common questions are answered straight from the data, without calling the AI model.
- **Three specialist agents.** Employee information, leave and attendance. One question can use more than one of them.
- **Access by role.** Employees see their own records, managers see their teams, and HR sees the whole company.
- **Private by design.** Salary, bank details and other highly confidential fields are never shown to anyone.
- **Read-only.** WorkMate never changes HR records.
- **Choice of model.** Works with Groq or Amazon Bedrock.

## What you can ask

| Topic | Example |
|---|---|
| Leave | *What percentage of my casual leave have I used this year?* |
| Attendance | *What is my attendance percentage this year?* |
| People | *Who is my reporting manager?* |
| Rankings | *Rank my team by leave days taken this year, highest first* |
| Company figures | *How many employees are in each department, in descending order?* |
| Probability | *What is the probability that an employee is absent on a Monday?* |

Team questions need a manager, and company-wide questions need HR or an executive. Switch person with **View as**.

## Quick start

**You need:** Python 3.11+, Node.js 20+ and a Groq or Amazon Bedrock API key.

**1. Get the code and install it**

```bash
git clone https://github.com/NeuralForge5/WorkMate.git
cd WorkMate

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r agentservice/requirements.txt -r gatewayservice/requirements.txt -r mcpservice/requirements.txt -r services/user_service/requirements.txt
npm install --prefix uiservice
```

**2. Add your model settings**

Copy `agentservice/.env.example` to `agentservice/.env`, then set one of these:

| Provider | Settings |
|---|---|
| Groq | `LLM_PROVIDER=groq`, `GROQ_API_KEY` and, if you like, `GROQ_MODEL_ID` |
| Amazon Bedrock | `LLM_PROVIDER=bedrock`, `AWS_BEARER_TOKEN_BEDROCK`, `AWS_REGION` and `BEDROCK_MODEL_ID` |

Keep `.env` files private. Git already ignores them.

**3. Start it**

```bash
python run_demo.py
```

Open **http://localhost:5173**, pick a person under **View as** and ask a question. Press `Ctrl+C` to stop. Logs are
written to `demo-logs/`.

<details>
<summary><b>Run it with Docker instead</b></summary>

<br>

Docker needs only `agentservice/.env` from step 2:

```bash
docker compose up --build
```

Open **http://localhost:5174**. Only your own computer can reach it. Stop it with `docker compose down`.

</details>

## How it works

```mermaid
flowchart LR
    UI["Chat screen<br/>React"] --> GW["Gateway"]
    GW --> AG["Agent service"]
    AG -->|common question| TOOLS["HR data tools<br/>MCP"]
    AG -->|anything else| LLM["AI model<br/>Groq or Bedrock"]
    LLM -->|picks a tool| TOOLS
    AG <-->|who may see what| US["User service"]
    TOOLS --> DB[("SQLite<br/>made-up data")]
```

1. The **gateway** receives the question and passes it to the **agent service**.
2. The **user service** decides whose records the person may see.
3. **Common questions** are answered directly from the data.
4. **Anything else** goes to the AI model, which picks a data tool, reads the result and writes the reply.
5. Replies written by the AI model are **checked** before they are shown.

## Access rules

| Role | Can see |
|---|---|
| Employee | Their own records |
| Manager or head of department | Their own records and those of everyone who reports to them, at any level |
| HR or executive | The whole company |

## Project structure

```text
WorkMate/
├── uiservice/          Chat screen
├── gatewayservice/     Single entry point
├── agentservice/       Employee, leave and attendance agents
├── mcpservice/         HR data tools, calculations and made-up data
├── services/           Access checks, audit log, leave and attendance rules
├── security/           Role definitions and access rules
├── libs/               Code shared by the services
├── tests/              Automated tests
├── docs/               Diagrams and notes
├── docker-compose.yml  Runs everything in containers
└── run_demo.py         Runs everything on your computer
```

## Data

The database, `mcpservice/data/synthetic_hr.db`, is created on first use and new days are added automatically. Its
field names follow greytHR's format. People and departments are defined in `libs/synthetic_org.py`. After changing
them, rebuild the data from the `mcpservice/` folder, with the project folder on `PYTHONPATH`:

```bash
python -m app.greythr.synthetic --rebuild
```

## Limits

- Replies written by the AI model can be slow on a free plan, and can sometimes be wrong. Check important figures.
- WorkMate can't apply for leave, approve it or change attendance.
- Anyone can act as anyone while `DEMO_MODE=true`. Add a real login before using real data.

## License

Released under the [MIT License](LICENSE).
