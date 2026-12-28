"""116 일봉 재생에 필요한 검증 함수만 제공한다. 외부 원본 조회는 허용하지 않는다."""

def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def 보관입력(*args, **kwargs):
    raise RuntimeError("외부 보관 입력을 사용하지 않는 오프라인 검증 전용 모듈입니다.")
