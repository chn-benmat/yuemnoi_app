"""Deterministic questionnaire checks and projection shared by the planner and the Clarify skill."""
from pydantic_core import PydanticCustomError

from app.domain.entities.catalog_guidance import GuidancePolicy
from app.domain.entities.clarification import ChoiceOption, QuestionStep

BUDGET_DIMENSION = "budget_max"


def all_choices(question):
    """ช้อยส์ที่แสดงจริงทั้งหมด รวมช้อยส์ "ไม่จำกัด" ที่โมเดลแยกไว้"""
    return [*question.choices, *([question.unrestricted_choice] if question.unrestricted_choice else [])]


def validate_unique_questions(questions) -> None:
    # รหัสคำถามใช้ผูก branch และคำตอบ ส่วน dimension ซ้ำแปลว่าถามเรื่องเดียวกันสองครั้ง
    ids, dimensions = [q.id for q in questions], [q.dimension for q in questions]
    if len(ids) != len(set(ids)) or len(dimensions) != len(set(dimensions)):
        raise PydanticCustomError("plan_duplicate_question_id_or_dimension", "Duplicate question ID or dimension")


def validate_question_version(question, actual_ids, policy: GuidancePolicy, *, preserve_label=False) -> None:
    """ตรวจช้อยส์ชุดเดียว (คำถามหลักหรือ branch) ตามขอบเขต UI และ choice policy"""
    choices = all_choices(question)
    if len(question.title) > policy.title_max_characters or not 1 <= len(choices) <= policy.max_options:
        raise PydanticCustomError("plan_question_exceeds_ui_bounds", "Question exceeds UI bounds")
    choice_policy = policy.choice_policy
    if choice_policy is not None:
        minimum, maximum = ((choice_policy.budget_total, choice_policy.budget_total) if preserve_label
                            else (choice_policy.regular_min, choice_policy.regular_max))
        if not minimum <= len(choices) <= maximum:
            raise PydanticCustomError('plan_question_choice_count_mismatch', 'Choice count violates the questionnaire policy',
                {'provider_requirement': 'Use the configured questionnaire choice policy: ' + choice_policy.model_dump_json() +
                    '. Budget choices include one unrestricted option; ordinary choices answer the actual unknown dimension.'})
    for attr in ("id", "label"):
        values = [getattr(c, attr) for c in choices]
        if len(values) != len(set(values)):
            raise PydanticCustomError("plan_duplicate_choice", "Duplicate choice")
    values = [c.label if preserve_label else c.value for c in choices]
    if len(values) != len(set(values)):
        raise PydanticCustomError("plan_distinct_choices_must_preserve_distinct_answer_values", "Distinct choices must preserve distinct answer values")
    for choice in choices:
        if len(choice.label) > policy.option_max_characters or not set(choice.supporting_item_ids) <= actual_ids:
            raise PydanticCustomError("plan_invalid_choice_label_or_evidence", "Invalid choice label or evidence")


def validate_question_structure(questions, actual_ids, policy: GuidancePolicy) -> None:
    """ตรวจ branch ตามเงื่อนไข ช้อยส์ "ไม่จำกัด" ของงบ และรหัสช้อยส์หลัง projection ไม่ชนกัน"""
    previous_questions = {}
    for question in questions:
        if question.branches:
            sources = {branch.source_question_id for branch in question.branches}
            if len(sources) != 1 or not sources <= previous_questions.keys():
                raise PydanticCustomError('plan_branch_requires_an_earlier_question', 'A conditional question must reference one earlier question')
            source = previous_questions[next(iter(sources))]
            option_ids = [branch.source_option_id for branch in question.branches]
            if len(option_ids) != len(set(option_ids)) or set(option_ids) != {choice.id for choice in all_choices(source)}:
                raise PydanticCustomError('plan_branch_choice_coverage_invalid', 'Conditional versions must cover the exact earlier choice IDs')
        budget = question.dimension == BUDGET_DIMENSION
        for version in (question, *question.branches):
            if budget and version.unrestricted_choice is None:
                raise PydanticCustomError('plan_budget_requires_an_unrestricted_choice', 'Budget versions must include an explicit no-ceiling choice')
            validate_question_version(version, actual_ids, policy, preserve_label=budget)
        projected_ids = [c.id for c in all_choices(question)] + [
            f'{branch.source_option_id}:{c.id}' for branch in question.branches for c in all_choices(branch)]
        if len(projected_ids) != len(set(projected_ids)):
            raise PydanticCustomError('plan_duplicate_projected_choice_id', 'Conditional choice IDs must remain unique')
        previous_questions[question.id] = question


def question_steps(planned, batch) -> list[QuestionStep]:
    questions = []
    for index, question in enumerate(planned):
        # งบส่งข้อความที่ผู้ใช้เลือกทั้งประโยค ป้องกันค่าตัวเลขล้วนทำหน่วยหาย
        def projected(c, prefix=''):
            return ChoiceOption(id=prefix+c.id, label=c.label,
                action_value=c.label if question.dimension == BUDGET_DIMENSION else c.value)
        choices = [projected(c) for c in all_choices(question)]
        branches = {branch.source_option_id: [projected(c, f'{branch.source_option_id}:')
            for c in all_choices(branch)] for branch in question.branches}
        questions.append(QuestionStep(id=f'{batch}:{question.id}', dimension=question.dimension,
            title=question.title, options=[c.label for c in choices],
            choices=choices + [c for branch in branches.values() for c in branch],
            step=index+1, total_steps=len(planned),
            branch_question_id=f'{batch}:{question.branches[0].source_question_id}' if question.branches else None,
            branch_choices=branches,
            branch_titles={branch.source_option_id: branch.title for branch in question.branches},
            branch_options={key: [c.label for c in value] for key, value in branches.items()}))
    return questions


def choice_support(planned, steps: list[QuestionStep]) -> list[dict]:
    """แผนที่ช้อยส์ -> supporting_item_ids สำหรับผู้ตรวจเท่านั้น (ไม่อยู่ใน DTO/SSE)

    question_steps ตัด supporting_item_ids ออกจาก DTO สาธารณะ ผู้ตรวจจึงไม่เห็นว่าช้อยส์อ้างสินค้าใด
    รหัสคำถาม/ช้อยส์ใช้ค่าเดียวกับที่ projection สร้าง เพื่อให้ผู้ตรวจจับคู่กับร่างได้ตรงตัว
    """
    evidence = []
    for question, step in zip(planned, steps):
        choices = [{"id": c.id, "supporting_item_ids": list(c.supporting_item_ids)} for c in all_choices(question)]
        choices += [{"id": f'{branch.source_option_id}:{c.id}', "supporting_item_ids": list(c.supporting_item_ids)}
                    for branch in question.branches for c in all_choices(branch)]
        evidence.append({"question_id": step.id, "choices": choices})
    return evidence
