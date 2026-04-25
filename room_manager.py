import threading
import time


class RoomManager:
    def __init__(self):
        self.rooms = {}
        self.lock = threading.Lock()

    def create_room(self, quiz_id, room_code, host_sid):
        with self.lock:
            self.rooms[room_code] = {
                "quiz_id": quiz_id,
                "host_sid": host_sid,
                "participants": {},
                "current_question_index": -1,
                "current_question": None,
                "timer_running": False,
                "status": "waiting",
                "answer_distribution": [0, 0, 0, 0],
            }
            return self.rooms[room_code]

    def add_participant(self, room_code, participant_id, nickname, sid):
        with self.lock:
            room = self.rooms.get(room_code)
            if not room:
                return None
            room["participants"][participant_id] = {
                "nickname": nickname,
                "score": room["participants"].get(participant_id, {}).get("score", 0),
                "streak": room["participants"].get(participant_id, {}).get("streak", 0),
                "sid": sid,
                "answered": False,
                "last_points": 0,
            }
            return room["participants"][participant_id]

    def set_current_question(self, room_code, question, index):
        with self.lock:
            room = self.rooms.get(room_code)
            if not room:
                return
            room["current_question"] = question
            room["current_question_index"] = index
            room["answer_distribution"] = [0, 0, 0, 0]
            for pdata in room["participants"].values():
                pdata["answered"] = False

    def calculate_score(self, is_correct, response_ms, time_limit_ms, streak):
        if not is_correct:
            return 0
        base = 1000
        capped = max(0, min(response_ms, time_limit_ms))
        speed_bonus = int(500 * (1 - capped / max(1, time_limit_ms)))
        streak_multiplier = 1.0 + (min(streak, 5) * 0.1)
        return int((base + speed_bonus) * streak_multiplier)

    def record_answer(self, room_code, participant_id, selected_index, response_ms):
        with self.lock:
            room = self.rooms.get(room_code)
            if not room:
                return None
            participant = room["participants"].get(participant_id)
            question = room["current_question"]
            if not participant or not question or participant["answered"]:
                return None

            participant["answered"] = True
            if 0 <= selected_index <= 3:
                room["answer_distribution"][selected_index] += 1

            is_correct = selected_index == question["correct_index"]
            if is_correct:
                participant["streak"] += 1
            else:
                participant["streak"] = 0

            points = self.calculate_score(
                is_correct=is_correct,
                response_ms=response_ms,
                time_limit_ms=question["time_limit"] * 1000,
                streak=participant["streak"],
            )
            participant["score"] += points
            participant["last_points"] = points

            return {
                "is_correct": is_correct,
                "correct_index": question["correct_index"],
                "points_earned": points,
                "new_score": participant["score"],
                "streak": participant["streak"],
                "all_answered": all(p["answered"] for p in room["participants"].values()),
                "distribution": list(room["answer_distribution"]),
            }

    def get_leaderboard(self, room_code):
        with self.lock:
            room = self.rooms.get(room_code)
            if not room:
                return []
            rankings = [
                {
                    "participant_id": pid,
                    "nickname": pdata["nickname"],
                    "score": pdata["score"],
                    "streak": pdata["streak"],
                    "last_points": pdata.get("last_points", 0),
                }
                for pid, pdata in room["participants"].items()
            ]
            rankings.sort(key=lambda r: (r["score"], r["streak"]), reverse=True)
            for idx, row in enumerate(rankings, start=1):
                row["rank"] = idx
            return rankings

    def advance_question(self, room_code, questions):
        with self.lock:
            room = self.rooms.get(room_code)
            if not room:
                return None, None
            next_index = room["current_question_index"] + 1
            if next_index >= len(questions):
                room["status"] = "finished"
                return None, None
            question = questions[next_index]
            room["current_question"] = question
            room["current_question_index"] = next_index
            room["answer_distribution"] = [0, 0, 0, 0]
            for pdata in room["participants"].values():
                pdata["answered"] = False
            return question, next_index

    def get_player_count(self, room_code):
        with self.lock:
            room = self.rooms.get(room_code)
            return len(room["participants"]) if room else 0

    def start_timer(self, room_code, socketio, on_expire=None):
        def timer_job():
            with self.lock:
                room = self.rooms.get(room_code)
                if not room or not room["current_question"]:
                    return
                room["timer_running"] = True
                ttl = room["current_question"]["time_limit"]

            for remaining in range(ttl, -1, -1):
                socketio.emit("time_tick", {"seconds_left": remaining}, to=room_code)
                if remaining == 0:
                    break
                time.sleep(1)

            with self.lock:
                room = self.rooms.get(room_code)
                if room:
                    room["timer_running"] = False

            if on_expire:
                on_expire(room_code)

        socketio.start_background_task(timer_job)


room_manager = RoomManager()
