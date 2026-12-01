"""SUPERVISOR AGENT - the boss. It calls every other agent in the right order,
owns the Failed -> Re-clean loop, and has NO Streamlit code (so it is easy to test
and to reuse from scripts or the MCP server).

   phase1_plan()    : profile -> plan                       (then WAIT for human approval)
   phase2_execute() : execute -> validate -> (re-clean) -> insights -> report
"""

from csv_uploader import ProfilingAgent
from planner_executor import CleaningExecutor, CleaningPlannerAgent
from utils import safe_print
from validation_report import InsightsAgent, ReportAgent, ValidationAgent


PREP = {"standardize_nulls", "strip_whitespace", "convert_numeric", "convert_datetime"}


class Supervisor:
    def __init__(self, api_key="", max_retries=3, logger=safe_print):
        self.api_key = api_key
        self.max_retries = max_retries
        self.log = logger
        self.profiler = ProfilingAgent()
        self.planner = CleaningPlannerAgent()
        self.executor = CleaningExecutor()
        self.validator = ValidationAgent()
        self.insights = InsightsAgent()
        self.reporter = ReportAgent()

    # ---- Phase 1 -----------------------------------------------------------
    def phase1_plan(self, df):
        self.log("🧭 Supervisor: pipeline started")
        profile = self.profiler.run(df)
        self.log("🔍 %s: %d rows, %d cols, %d missing, %d duplicates" % (
            self.profiler.name, profile["rows"], profile["columns"],
            profile["total_missing"], profile["duplicate_rows"]))
        plan, used_llm = self.planner.run(profile, self.api_key, logger=self.log)
        prep = [s for s in plan if s["action"] in PREP]
        if prep:
            sim, _ = self.executor.run(df, prep)
            have = {(s["action"], s["column"]) for s in plan}
            plan += self.planner.fill_steps(self.profiler.run(sim), skip=have)
            for i, s in enumerate(plan):
                s["id"] = i + 1
        self.log("📝 %s: %d steps (%s)" % (
            self.planner.name, len(plan), "LLM" if used_llm else "rule-based"))
        return profile, plan

    # ---- Phase 2 -----------------------------------------------------------
    def phase2_execute(self, df, approved_plan):
        cleaned, all_log = self.executor.run(df, approved_plan)
        self.log("⚙️ %s: ran %d approved steps" % (self.executor.name, len(approved_plan)))

        full_plan = list(approved_plan)
        validation = self.validator.run(df, cleaned, full_plan)

        attempt = 0
        while not validation["passed"] and attempt < self.max_retries:
            attempt += 1
            self.log("🔁 Validation FAILED (%d issues) → re-clean attempt %d" % (
                len(validation["issues"]), attempt))
            repair = self.validator.repair_plan(cleaned, validation["issues"])
            if not repair:
                break
            cleaned, rlog = self.executor.run(cleaned, repair)
            all_log += ["[repair %d] %s" % (attempt, x) for x in rlog]
            full_plan += repair
            validation = self.validator.run(df, cleaned, full_plan)

        self.log("✅ Validation PASSED" if validation["passed"]
                 else "⚠️ Validation still has issues")

        insights = self.insights.run(df, cleaned, self.api_key, logger=self.log)
        self.log("💡 %s: insights ready" % self.insights.name)

        report = self.reporter.build(df, cleaned, all_log, validation, insights, attempt)
        return {"cleaned": cleaned, "validation": validation, "insights": insights,
                "report": report, "log": all_log}
