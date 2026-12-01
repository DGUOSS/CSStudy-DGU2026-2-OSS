from tests.conftest import make_admin, make_pdf


def test_subject_course_flow(client, login, session):
    assert client.post("/api/v1/subjects", json={"name": "자료구조"}).status_code == 401
    login()
    # 일반 사용자는 직접 만들 수 없고 요청(course-requests)을 해야 한다
    assert client.post("/api/v1/subjects", json={"name": "자료구조"}).status_code == 403
    make_admin(session)
    subject = client.post("/api/v1/subjects", json={"name": "자료구조"}).json()
    assert client.post("/api/v1/subjects", json={"name": "자료구조"}).status_code == 409

    course = client.post(
        "/api/v1/courses", json={"subject_id": subject["id"], "professor_name": "홍길동"}
    ).json()
    assert course["professor_name"] == "홍길동"
    dup = client.post(
        "/api/v1/courses", json={"subject_id": subject["id"], "professor_name": "홍길동"}
    )
    assert dup.status_code == 409

    subjects = client.get("/api/v1/subjects").json()
    assert subjects == [{"id": subject["id"], "name": "자료구조", "code": None, "course_count": 1}]
    assert len(client.get(f"/api/v1/subjects/{subject['id']}/courses").json()) == 1

    r = client.patch(f"/api/v1/courses/{course['id']}", json={"exam_info": "중간 40%"})
    assert r.json()["exam_info"] == "중간 40%"
    assert client.get("/api/v1/courses/999").status_code == 404


def test_upload_pdf(client, login, course_with_problems, enroll):
    cid = course_with_problems["course"].id
    files = {
        "file": (
            "week1.pdf",
            make_pdf(["pointer stores address", "array is contiguous"]),
            "application/pdf",
        )
    }
    data = {"kind": "lecture", "title": "1주차"}
    assert (
        client.post(f"/api/v1/courses/{cid}/materials", files=files, data=data).status_code == 401
    )

    login()
    enroll(course_with_problems["course"].subject_id)
    r = client.post(f"/api/v1/courses/{cid}/materials", files=files, data=data)
    assert r.status_code == 201, r.text
    m = r.json()
    assert m["page_count"] == 2 and m["uploader_name"] == "민제"

    page = client.get(f"/api/v1/materials/{m['id']}/pages/2").json()
    assert "contiguous" in page["text"]
    assert client.get(f"/api/v1/materials/{m['id']}/pages/3").status_code == 404
    assert len(client.get(f"/api/v1/courses/{cid}/materials").json()) == 1


def test_upload_rejects_non_pdf(client, login, course_with_problems, enroll):
    login()
    enroll(course_with_problems["course"].subject_id)
    cid = course_with_problems["course"].id
    r = client.post(
        f"/api/v1/courses/{cid}/materials",
        files={"file": ("a.txt", b"hello", "text/plain")},
        data={"kind": "lecture", "title": "t"},
    )
    assert r.status_code == 400
    r = client.post(
        f"/api/v1/courses/{cid}/materials",
        files={"file": ("a.pdf", b"not a pdf", "application/pdf")},
        data={"kind": "lecture", "title": "t"},
    )
    assert r.status_code == 400


def test_diff_skips_materials_with_very_different_page_counts():
    """856쪽 교재 같은 자료와는 쪽 비교를 하지 않는다(업로드 때 무료 서버 메모리 초과 방지)."""
    from types import SimpleNamespace

    from app.features.materials.versioning import diff_pages

    page = "패킷 교환은 데이터를 작은 묶음으로 나누어 보낸다. " * 3
    book = SimpleNamespace(id=1, pages=[page] + ["다른 내용의 교재 쪽입니다 " * 5] * 99)
    lecture = SimpleNamespace(id=2, pages=[page, "다음 쪽 내용 " * 5])
    d = diff_pages([page, "새로운 쪽입니다 " * 5], [book])
    assert d.same == 0 and d.new == 2 and d.replaced == []  # 100쪽 vs 2쪽: 비교 안 함
    d = diff_pages([page, "새로운 쪽입니다 " * 5], [lecture])
    assert d.same == 1 and d.new == 1  # 쪽 수가 비슷하면 그대로 비교
