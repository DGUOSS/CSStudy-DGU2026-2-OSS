"""챕터 목록, 문제 출제, 채점."""

from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import func, select

from app.core.db import SessionDep
from app.core.security import CurrentUser
from app.features.courses.router import get_course_or_404
from app.features.enrollments.service import require_course_access
from app.features.mastery.service import concept_states
from app.features.misconceptions.service import visible_for
from app.features.problems.generation import schedule_if_low
from app.features.problems.service import concepts_of, pick_problems
from app.models import Attempt, Chapter, Concept, Material, Problem

router = APIRouter(tags=["problems"])


class ChapterOut(BaseModel):
    id: int
    order: int
    title: str
    concepts: list[str]
    problem_count: int  # 객관식(퀴즈에 나오는 것)
    essay_count: int  # 서술형(종이 시험에만)


class ConceptRef(BaseModel):
    id: int
    name: str


class ProblemOut(BaseModel):
    """풀이 화면용. 정답은 넣지 않는다."""

    id: int
    chapter_id: int
    question: str
    choices: list[str]
    concepts: list[ConceptRef]
    origin: str


class AttemptIn(BaseModel):
    chosen_index: int


class SourceOut(BaseModel):
    material_id: int
    title: str
    page: int | None


class MasteryChange(BaseModel):
    concept_id: int
    name: str
    before: float
    after: float


class AttemptMisconception(BaseModel):
    """고른 오답에 미리 붙여 둔 오개념(보여 줘도 되는 것만)."""

    label: str
    hypothesis: str
    explanation: str
    evidence: str | None
    source: SourceOut | None
    status: str  # auto = AI 추정, approved = 관리자 확인


class AttemptResult(BaseModel):
    correct: bool
    answer_index: int
    explanation: str
    evidence: str | None
    source: SourceOut | None
    mastery: list[MasteryChange]
    misconception: AttemptMisconception | None = None


_concepts_of = concepts_of


@router.get("/courses/{course_id}/chapters")
def list_chapters(course_id: int, session: SessionDep, user: CurrentUser) -> list[ChapterOut]:
    require_course_access(session, user, get_course_or_404(session, course_id))
    chapters = session.exec(
        select(Chapter).where(Chapter.course_id == course_id).order_by(Chapter.order)
    ).all()
    ids = [ch.id for ch in chapters]
    # 챕터마다 따로 조회하면 DB 왕복이 챕터 수만큼 늘어나서 한 번에 모아 온다
    names: dict[int, list[str]] = {i: [] for i in ids}
    for chapter_id, name in session.exec(
        select(Concept.chapter_id, Concept.name)
        .where(Concept.chapter_id.in_(ids))
        .order_by(Concept.id)
    ).all():
        names[chapter_id].append(name)
    counts: dict[tuple[int, bool], int] = {}
    for chapter_id, qtype, n in session.exec(
        select(Problem.chapter_id, Problem.qtype, func.count())
        .where(Problem.chapter_id.in_(ids))
        .group_by(Problem.chapter_id, Problem.qtype)
    ).all():
        key = (chapter_id, qtype == "mcq")
        counts[key] = counts.get(key, 0) + n
    return [
        ChapterOut(
            id=ch.id,
            order=ch.order,
            title=ch.title,
            concepts=names[ch.id],
            problem_count=counts.get((ch.id, True), 0),
            essay_count=counts.get((ch.id, False), 0),
        )
        for ch in chapters
    ]


@router.get("/chapters/{chapter_id}/problems")
def next_problems(
    chapter_id: int,
    session: SessionDep,
    user: CurrentUser,
    count: int = Query(default=5, ge=1, le=20),
    unanswered_only: bool = False,
    exclude_ids: Annotated[list[int] | None, Query()] = None,
) -> list[ProblemOut]:
    """다음에 풀 문제를 고른다.

    우선순위: ① 아직 한 번도 안 나온 개념이 들어간 문제 ② 아직 안 푼 문제
    ③ 숙련도가 낮은 개념의 문제. 같으면 id 순.
    이어 풀 때는 이미 푼 문제와 현재 퀴즈에 포함된 문제를 뺄 수 있다.
    """
    chapter = session.get(Chapter, chapter_id)
    if chapter is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "챕터가 없습니다")
    require_course_access(session, user, get_course_or_404(session, chapter.course_id))
    problems = session.exec(
        select(Problem).where(Problem.chapter_id == chapter_id, Problem.qtype == "mcq")
    ).all()  # 퀴즈는 객관식만(서술형은 종이 시험에서)
    excluded = set(exclude_ids or [])
    picked = pick_problems(
        session,
        user.id,
        [p for p in problems if p.id not in excluded],
        count,
        unanswered_only=unanswered_only,
    )
    concepts = _concepts_of(session, [p.id for p in picked])

    return [
        ProblemOut(
            id=p.id,
            chapter_id=p.chapter_id,
            question=p.question,
            choices=p.choices,
            concepts=[ConceptRef(id=c.id, name=c.name) for c in concepts[p.id]],
            origin=p.origin,
        )
        for p in picked
    ]


@router.post("/problems/{problem_id}/attempts")
def submit_attempt(
    problem_id: int,
    body: AttemptIn,
    session: SessionDep,
    user: CurrentUser,
    background_tasks: BackgroundTasks,
) -> AttemptResult:
    problem = session.get(Problem, problem_id)
    if problem is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "문제가 없습니다")
    chapter = session.get(Chapter, problem.chapter_id)
    require_course_access(session, user, get_course_or_404(session, chapter.course_id))
    if not 0 <= body.chosen_index < len(problem.choices):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "보기 번호가 잘못됐습니다")

    concepts = _concepts_of(session, [problem.id])[problem.id]
    ids = [c.id for c in concepts]
    before = concept_states(session, user.id, ids)

    correct = body.chosen_index == problem.answer_index
    session.add(
        Attempt(
            user_id=user.id, problem_id=problem.id, chosen_index=body.chosen_index, correct=correct
        )
    )
    session.commit()
    schedule_if_low(background_tasks, session, chapter.course_id, user.id, chapter.id, problem.id)
    after = concept_states(session, user.id, ids)

    source = None
    if problem.source_material_id:
        material = session.get(Material, problem.source_material_id)
        if material:
            source = SourceOut(
                material_id=material.id, title=material.title, page=problem.source_page
            )

    misconception = None
    if not correct:
        m = visible_for(session, [problem.id]).get((problem.id, body.chosen_index))
        if m:
            src = session.get(Material, m.source_material_id) if m.source_material_id else None
            misconception = AttemptMisconception(
                label=m.label,
                hypothesis=m.hypothesis,
                explanation=m.explanation,
                evidence=m.evidence,
                source=SourceOut(material_id=src.id, title=src.title, page=m.source_page)
                if src
                else None,
                status=m.status,
            )

    return AttemptResult(
        misconception=misconception,
        correct=correct,
        answer_index=problem.answer_index,
        explanation=problem.explanation,
        evidence=problem.evidence,
        source=source,
        mastery=[
            MasteryChange(
                concept_id=c.id, name=c.name, before=before[c.id].mastery, after=after[c.id].mastery
            )
            for c in concepts
        ],
    )
