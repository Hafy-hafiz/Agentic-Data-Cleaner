# 🧹 Agentic Data Cleaner

**An AI-assisted data-cleaning tool where a team of agents proposes the fixes and you stay in control.**

Upload a messy CSV → see exactly what is wrong → approve the fixes you agree with → download clean data, a quality report, charts and a Power BI starter kit.

---

## 💡 The Idea

### The problem
Analysts and students spend a large share of their time cleaning data by hand: removing duplicates, fixing blanks, standardising dates, trimming spaces, handling outliers. Doing it manually is slow and easy to get wrong. Fully automatic cleaners are risky, because they can silently delete or change data you needed.

### Our solution
A **human-in-the-loop, multi-agent pipeline**:

1. **Agents do the thinking.** One agent profiles the data, another plans the fixes, another executes, another validates the result.
2. **You make the decisions.** Every proposed step is shown with a reason, and nothing runs until you approve it.
3. **The AI never runs code.** Claude only chooses from a fixed list of 10 safe cleaning actions. The actual work is done by tested pandas code.
4. **It checks its own work.** If validation fails, a repair plan runs automatically (up to a retry limit).
5. **It works without AI too.** With no API key, a rule-based planner takes over, so the app never breaks.

### Who it is for
Data analysts, students, and anyone who gets messy spreadsheets and wants a fast, transparent, safe way to clean them before analysis or Power BI.

---

## ✨ Features

- Robust CSV loading: any encoding, Excel BOM, `;` / tab / `|` separators, 50 MB limit
- Automatic data profiling: missing values, duplicates, outliers, numbers and dates stored as text, mixed casing
- AI-generated cleaning plan with a reason for every step
- Approve or reject each step with checkboxes
- Safe execution: whitelisted actions only, and no step may delete more than 5% of rows
- Validation with an automatic **Failed → Re-clean** loop
- Before/after metrics, AI-written insights, and a markdown cleaning report
- Interactive Plotly charts and a downloadable HTML dashboard
- Power BI starter kit (measures, queries, theme, blueprint)

---

## 🔄 How it works

```
 Upload CSV
     │
     ▼
 Profiling Agent ──► Cleaning Planner Agent ──► 👤 YOU APPROVE
                                                    │
                                                    ▼
                    ┌────────────────────── Cleaning Executor
                    │                               │
              Re-clean (repair plan)                ▼
                    ▲                       Validation Agent
                    └────────── fail ◄──────────────┤
                                                  pass
                                                    ▼
                        Insights Agent ─► Report Agent ─► Dashboard + Power BI kit
```

The 10 actions Claude may choose from: `standardize_nulls`, `strip_whitespace`, `standardize_case`, `convert_numeric`, `convert_datetime`, `drop_duplicates`, `fill_missing`, `drop_rows_missing`, `drop_column`, `clip_outliers`.

---

## 🧰 Tech Stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite, Plotly.js, react-markdown |
| Backend | Python, FastAPI, Uvicorn |
| Data | pandas, NumPy |
| Charts | Plotly |
| AI (optional) | Anthropic Claude API |

---

## 📁 Project Structure

```
project/
├── backend/
│   ├── server.py                    # FastAPI routes and sessions
│   ├── supervisor.py                # runs the agents in order
│   ├── csv_uploader.py              # CSV loader + Profiling Agent
│   ├── planner_executor.py          # Planner + Executor agents
│   ├── validation_report.py         # Validation, Insights, Report agents
│   ├── combined_dashboard_agent.py  # charts, HTML dashboard, Power BI kit
│   ├── utils.py                     # constants, Claude call, helpers
│   └── requirements.txt
└── frontend/                        # React app (must sit next to backend/)
    ├── package.json
    ├── vite.config.js
    ├── index.html
    └── src/ (main.jsx, App.jsx, styles.css)
```

---

## 🚀 How to Run

### Prerequisites
- **Python 3.9+**
- **Node.js 20.19+** (or 22.12+)
- *Optional:* an Anthropic API key

### 1. Start the backend
```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn server:app --reload --port 8000
```
Check it: http://localhost:8000/api/health should return `{"status":"ok", ...}`.

### 2. Start the frontend
Open a **second terminal**:
```bash
cd frontend
npm install
npm run dev
```
Open **http://localhost:5173**.

### 3. (Optional) Enable Claude
Pick one:
- paste your key into the key box in the web page, **or**
- set it before starting the backend:
  ```bash
  export ANTHROPIC_API_KEY="sk-ant-..."     # Windows: set ANTHROPIC_API_KEY=sk-ant-...
  ```

With no key the app still works using the rule-based planner.

### 4. (Optional) Run as a single app
```bash
cd frontend && npm run build
```
Restart the backend, then open **http://localhost:8000**. FastAPI now serves both the API and the UI.

---

## 🖱️ Using the App

1. **Drop a CSV** onto the upload area.
2. **Review the plan.** Each step shows what it does and why. Untick any you don't want.
3. Click **Run approved steps**.
4. Explore the tabs: **Overview, Data, Charts, Insights, Report, Power BI kit, Logs**.
5. **Download** the cleaned CSV, report, dashboard or Power BI kit.
6. Click **Clear** to remove the data and start again.

### Try it with this sample
Save as `sample.csv` and upload it:
```csv
name,age,city,joined
Alice, 25 ,NYC,01/02/2024
bob,N/A,nyc,2024-03-05
Alice, 25 ,NYC,01/02/2024
Carol,300,LA,
```
You should see steps for null tokens, whitespace, text case, duplicates, missing values and the outlier age.

---

## ⚙️ Configuration

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | none | Server-side Claude key |
| `CLAUDE_MODEL` | `claude-sonnet-5-5` | Model for planning and insights |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Allowed frontend origins |

---

## 🛠️ Troubleshooting

| Problem | Fix |
|---|---|
| Upload fails or network error | Backend isn't running on port 8000 |
| "Session not found or expired" | Sessions live in memory for 2 hours. Upload again |
| Plan says "rule-based" | No API key, or the Claude call failed. Check the Logs tab |
| Charts tab empty | Install `plotly` on the server |
| Blank page at port 8000 | Run `npm run build` and keep `frontend/` next to `backend/` |
| CORS error | Add your frontend URL to `CORS_ORIGINS` |

---

## ⚠️ Limitations
- Sessions are stored in memory, so they are lost on restart.
- The browser shows only the first 200 rows. Download the CSV for everything.
- There is no login. Add authentication and HTTPS before exposing it publicly.

---

## 🔮 Future Ideas
- Chat with your cleaned data
- Persistent sessions (Redis or a database)
- Excel and JSON input
- User-defined cleaning rules
- Undo for individual steps
