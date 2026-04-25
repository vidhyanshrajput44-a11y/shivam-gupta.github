from flask import request
from flask_socketio import emit, join_room

from models import Answer, Participant, Question, Quiz, db
from room_manager import room_manager


def serialize_question(question):
    return {
        "id": question.id,
        "text": question.text,
        "options": question.options,
        "correct_index": question.correct_index,
        "time_limit": question.time_limit,
    }


def load_quiz_questions(room_code):
    quiz = Quiz.query.filter_by(room_code=room_code).first()
    if not quiz:
        return None, []
    questions = Question.query.filter_by(quiz_id=quiz.id).order_by(Question.order.asc(), Question.id.asc()).all()
    return quiz, [serialize_question(q) for q in questions]


def register_socket_events(socketio):
    @socketio.on("join_room")
    def on_join_room(data):
        room_code = (data.get("room_code") or "").strip().upper()
        nickname = (data.get("nickname") or "").strip()[:50]
        participant_id = data.get("participant_id")
        is_host = bool(data.get("is_host"))
        if not room_code:
            emit("error_message", {"message": "Missing room code"})
            return

        join_room(room_code)
        quiz = Quiz.query.filter_by(room_code=room_code).first()
        if not quiz:
            emit("error_message", {"message": "Room not found"})
            return

        if is_host:
            room_manager.create_room(quiz.id, room_code, request.sid)
            emit("room_joined", {"quiz_title": quiz.title, "player_count": room_manager.get_player_count(room_code)})
            return

        if participant_id is None:
            p = Participant(quiz_id=quiz.id, nickname=nickname or "Player")
            db.session.add(p)
            db.session.commit()
            participant_id = p.id

        room_manager.add_participant(room_code, participant_id, nickname or "Player", request.sid)
        player_count = room_manager.get_player_count(room_code)
        emit(
            "room_joined",
            {
                "participant_id": participant_id,
                "quiz_title": quiz.title,
                "player_count": player_count,
            },
        )
        emit("player_joined", {"nickname": nickname, "player_count": player_count}, to=room_code)

    @socketio.on("host_start")
    def on_host_start(data):
        room_code = (data.get("room_code") or "").strip().upper()
        quiz, questions = load_quiz_questions(room_code)
        if not quiz or not questions:
            emit("error_message", {"message": "No quiz/questions found"})
            return

        room = room_manager.rooms.get(room_code)
        if not room:
            room_manager.create_room(quiz.id, room_code, request.sid)
            room = room_manager.rooms.get(room_code)
        room["status"] = "active"
        quiz.status = "active"
        db.session.commit()

        question, idx = room_manager.advance_question(room_code, questions)
        if question is None:
            return
        socketio.emit(
            "question_start",
            {"question": question, "index": idx + 1, "total": len(questions), "time_limit": question["time_limit"]},
            to=room_code,
        )
        room_manager.start_timer(room_code, socketio)

    @socketio.on("submit_answer")
    def on_submit_answer(data):
        room_code = (data.get("room_code") or "").strip().upper()
        participant_id = data.get("participant_id")
        question_id = data.get("question_id")
        selected_index = int(data.get("selected_index", -1))
        response_time_ms = int(data.get("response_time_ms", 0))

        result = room_manager.record_answer(room_code, participant_id, selected_index, response_time_ms)
        if not result:
            return

        answer = Answer(
            participant_id=participant_id,
            question_id=question_id,
            selected_index=selected_index,
            is_correct=result["is_correct"],
            response_time_ms=response_time_ms,
            points_earned=result["points_earned"],
        )
        participant = Participant.query.get(participant_id)
        if participant:
            participant.score = result["new_score"]
            participant.streak = result["streak"]
        db.session.add(answer)
        db.session.commit()

        emit(
            "answer_result",
            {
                "is_correct": result["is_correct"],
                "correct_index": result["correct_index"],
                "points_earned": result["points_earned"],
                "new_score": result["new_score"],
                "streak": result["streak"],
            },
        )
        socketio.emit("answer_distribution", {"counts": result["distribution"]}, to=room_code)

        leaderboard = room_manager.get_leaderboard(room_code)
        socketio.emit("leaderboard", {"rankings": leaderboard}, to=room_code)

    @socketio.on("host_next")
    def on_host_next(data):
        room_code = (data.get("room_code") or "").strip().upper()
        quiz, questions = load_quiz_questions(room_code)
        if not quiz:
            return

        question, idx = room_manager.advance_question(room_code, questions)
        if question is None:
            quiz.status = "finished"
            db.session.commit()
            rankings = room_manager.get_leaderboard(room_code)
            socketio.emit("quiz_end", {"final_rankings": rankings}, to=room_code)
            return

        socketio.emit(
            "question_start",
            {"question": question, "index": idx + 1, "total": len(questions), "time_limit": question["time_limit"]},
            to=room_code,
        )
        room_manager.start_timer(room_code, socketio)

    @socketio.on("send_reaction")
    def on_send_reaction(data):
        room_code = (data.get("room_code") or "").strip().upper()
        emit(
            "reaction_burst",
            {"emoji": data.get("emoji", "🔥"), "nickname": data.get("nickname", "Player")},
            to=room_code,
        )
