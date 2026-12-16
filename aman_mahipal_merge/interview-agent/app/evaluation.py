"""Runs after the candidate submits: transcribe each answer, score it, then build the TA report."""
import logging
import traceback

from . import ai, config, db, proctoring

log = logging.getLogger("interview-agent")

# The recommendation is computed from the average score, not by the AI, so it is consistent and explainable.
RECOMMENDATION_BANDS = [
    (7.5, "strong_fit", "Strong fit - proceed to client interview"),
    (6.0, "proceed", "Proceed - good fit with some gaps"),
    (4.5, "borderline", "Borderline - TA to review recordings"),
    (0.0, "not_recommended", "Not recommended for this role"),
]


def recommendation_for(score: float) -> tuple[str, str]:
    for threshold, code, label in RECOMMENDATION_BANDS:
        if score >= threshold:
            return code, label
    return RECOMMENDATION_BANDS[-1][1:]


def evaluate_interview(interview_id: int) -> None:
    interview = db.get_interview(interview_id)
    if interview is None:
        return
    db.update_interview(interview_id, status="evaluating", error=None)
    try:
        questions = db.get_questions(interview_id)
        answers = {a["question_id"]: a for a in db.get_answers(interview_id)}
        items = []
        proctors, tab_total = [], 0   # on-screen checks: shown to TA, never scored

        for q in questions:
            answer = answers.get(q["id"])
            flags = []
            if q["serve_count"] > 1:
                flags.append(f"Question was loaded {q['serve_count']} times (page reloaded during the question)")

            if answer is None:
                items.append({"question_id": q["id"], "position": q["position"], "question": q["text"],
                              "category": q["category"], "answer_id": None, "transcript": "",
                              "score": 0, "covered": [], "missed": q["guide"].get("key_points", []),
                              "red_flags": [], "reasoning": "Not answered.", "summary": "Not answered.",
                              "flags": flags + ["No answer submitted"]})
                continue

            transcript = answer["transcript"]
            if transcript is None:
                hint = "Terms that may come up: " + "; ".join(q["guide"].get("key_points", []))
                transcript = ai.transcribe(answer["audio_path"], interview["role_title"], hint)
                db.update_answer(answer["id"], transcript=transcript)

            result = ai.score_answer(interview["role_title"], interview["job_description"], q, transcript,
                                     interview.get("seniority") or ai.DEFAULT_SENIORITY)
            db.update_answer(answer["id"], evaluation=result)

            if answer["tab_switches"]:
                flags.append(f"Left the interview tab {answer['tab_switches']} time(s) during this question")
            if answer["duration_seconds"] is not None and answer["duration_seconds"] < 10:
                flags.append(f"Very short answer ({answer['duration_seconds']:.1f}s)")
            if config.REQUIRE_CAMERA and not answer["video_path"]:
                flags.append("No camera video was recorded for this answer")
            if answer["camera_off"]:
                flags.append("Camera was off or blocked during part of this answer")
            if answer["retakes"]:
                flags.append(f"Re-recorded {answer['retakes']} time(s) before submitting (allowed)")

            proctor = proctoring.load(answer["proctor"])
            proctors.append(proctor)
            tab_total += answer["tab_switches"] or 0
            events = [{**e, "label": proctoring.LABELS.get(e["type"], e["type"]), "text": proctoring.describe(e)}
                      for e in (proctor or {}).get("events", [])]

            items.append({"question_id": q["id"], "position": q["position"], "question": q["text"],
                          "category": q["category"], "answer_id": answer["id"], "transcript": transcript,
                          "has_video": bool(answer["video_path"]),
                          "proctor_status": (proctor or {}).get("status", "off"), "proctor_events": events,
                          "duration_seconds": answer["duration_seconds"], **result, "flags": flags})

        overall = round(sum(i["score"] for i in items) / len(items), 1) if items else 0.0
        code, label = recommendation_for(overall)
        narrative = ai.write_report(interview["role_title"], interview["job_description"], items)

        integrity = proctoring.summarise(proctors, tab_total)
        report = {
            "overall_score": overall,
            "recommendation": code,
            "recommendation_label": label,
            **narrative,
            "questions": items,
            "integrity_flags": [f"Q{i['position']}: {f}" for i in items for f in i["flags"]],
            "integrity": integrity,
        }
        db.update_interview(interview_id, status="evaluated", evaluated_at=db.now(), report=report)
    except Exception as exc:  # keep the error visible to TA instead of failing silently
        log.error("Evaluation failed for interview %s\n%s", interview_id, traceback.format_exc())
        db.update_interview(interview_id, status="failed", error=f"{type(exc).__name__}: {exc}")
