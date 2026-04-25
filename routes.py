import json
import random
import string
from datetime import datetime

from flask import Blueprint, current_app, jsonify, redirect, render_template, request, session, url_for
from openai import OpenAI

from models import Participant, Question, Quiz, AdminProfile, db

routes_bp = Blueprint("routes", __name__)


def generate_room_code(length=6):
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))


@routes_bp.route("/")
def home():
    return render_template("index.html")


@routes_bp.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    profile = AdminProfile.query.first()
    
    # If no profile exists, show setup page to create one
    if not profile:
        if request.method == "POST":
            password = request.form.get("password", "")
            host_name = request.form.get("host_name", "Host")
            if password:
                new_profile = AdminProfile(password=password, host_name=host_name)
                db.session.add(new_profile)
                db.session.commit()
                session["is_admin"] = True
                return redirect(url_for("routes.admin_dashboard"))
            return render_template("admin/setup.html", error="Password is required")
        return render_template("admin/setup.html")

    # Normal login flow
    if request.method == "POST":
        password = request.form.get("password", "")
        if password == profile.password:
            session["is_admin"] = True
            return redirect(url_for("routes.admin_dashboard"))
        return render_template("admin/login.html", error="Invalid password")
    
    return render_template("admin/login.html")


@routes_bp.route("/admin/dashboard")
def admin_dashboard():
    if not session.get("is_admin"):
        return redirect(url_for("routes.admin_login"))
    return render_template("admin/dashboard.html")


@routes_bp.route("/admin/host/<room_code>")
def host_panel(room_code):
    if not session.get("is_admin"):
        return redirect(url_for("routes.admin_login"))
    quiz = Quiz.query.filter_by(room_code=room_code).first_or_404()
    return render_template("admin/host.html", quiz=quiz)


@routes_bp.route("/play/join")
def join_page():
    return render_template("play/join.html")


@routes_bp.route("/play/quiz")
def play_quiz():
    return render_template("play/quiz.html")


@routes_bp.route("/play/results")
def play_results():
    return render_template("play/results.html")


@routes_bp.route("/api/quiz/create", methods=["POST"])
def create_quiz():
    if not session.get("is_admin"):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    questions = data.get("questions") or []
    if not title:
        return jsonify({"error": "Quiz title is required"}), 400
    if not questions:
        return jsonify({"error": "At least one question is required"}), 400

    room_code = generate_room_code()
    while Quiz.query.filter_by(room_code=room_code).first():
        room_code = generate_room_code()

    quiz = Quiz(title=title, room_code=room_code, status="waiting", created_at=datetime.utcnow())
    db.session.add(quiz)
    db.session.flush()

    for order, q in enumerate(questions):
        question = Question(
            quiz_id=quiz.id,
            text=(q.get("text") or "").strip(),
            options=q.get("options") or [],
            correct_index=int(q.get("correct_index", 0)),
            time_limit=int(q.get("time_limit", 20)),
            order=order,
        )
        db.session.add(question)

    db.session.commit()
    return jsonify({"ok": True, "quiz_id": quiz.id, "room_code": room_code, "host_url": url_for("routes.host_panel", room_code=room_code)})


@routes_bp.route("/api/quiz/<room_code>")
def get_quiz(room_code):
    quiz = Quiz.query.filter_by(room_code=room_code).first()
    if not quiz:
        return jsonify({"error": "Room not found"}), 404
    return jsonify({"id": quiz.id, "title": quiz.title, "status": quiz.status, "room_code": quiz.room_code})


@routes_bp.route("/api/quiz/<room_code>/questions")
def get_questions(room_code):
    quiz = Quiz.query.filter_by(room_code=room_code).first_or_404()
    questions = (
        Question.query.filter_by(quiz_id=quiz.id)
        .order_by(Question.order.asc(), Question.id.asc())
        .all()
    )
    payload = [
        {
            "id": q.id,
            "text": q.text,
            "options": q.options,
            "correct_index": q.correct_index,
            "time_limit": q.time_limit,
            "order": q.order,
        }
        for q in questions
    ]
    return jsonify({"questions": payload})


@routes_bp.route("/api/participant/join", methods=["POST"])
def join_participant():
    data = request.get_json(silent=True) or {}
    room_code = (data.get("room_code") or "").strip().upper()
    nickname = (data.get("nickname") or "").strip()[:50]
    if not room_code or not nickname:
        return jsonify({"error": "room_code and nickname required"}), 400

    quiz = Quiz.query.filter_by(room_code=room_code).first()
    if not quiz:
        return jsonify({"error": "Room not found"}), 404

    participant = Participant(quiz_id=quiz.id, nickname=nickname)
    db.session.add(participant)
    db.session.commit()
    return jsonify({"ok": True, "participant_id": participant.id, "quiz_title": quiz.title})


@routes_bp.route("/api/generate-questions", methods=["POST"])
def generate_questions():
    if not session.get("is_admin"):
        return jsonify({"error": "Unauthorized"}), 401

    data = request.get_json(silent=True) or {}
    topic = (data.get("topic") or "").strip()
    count = int(data.get("count", 5))
    if not topic:
        return jsonify({"error": "Topic required"}), 400
    count = max(1, min(10, count))

    prompt = f"""Generate {count} quiz questions about '{topic}'.
Return ONLY valid JSON object with key "questions":
{{
  "questions": [
    {{
      "text": "Question text?",
      "options": ["A", "B", "C", "D"],
      "correct_index": 0,
      "time_limit": 20
    }}
  ]
}}"""

    client = OpenAI(api_key=current_app.config["OPENAI_API_KEY"])
    response = client.chat.completions.create(
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content
    parsed = json.loads(content)
    questions = parsed.get("questions", [])
    return jsonify({"questions": questions})
