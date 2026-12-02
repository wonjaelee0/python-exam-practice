"""브라우저(Pyodide)의 pandas 3.x · NumPy 2.x 출력을 elice 기준(Python 3.6 · pandas 1.1.5 · NumPy 1.19.5,
64비트 리눅스)과 같게 맞춘다. 기대출력은 CI의 Python 3.6 컨테이너가 만들고, 학생 코드는 브라우저가 실행하므로
두 환경에서 같은 코드가 같은 글자를 출력해야 채점이 맞는다.

맞추는 것 (tools/build.py와 같은 판으로 비교해 확인한 차이):
  - 문자열 열의 자료형: pandas 3은 'str', 1.x는 'object'          → future.infer_string = False
  - value_counts() 결과 이름: 3은 'count'/'proportion' + 인덱스 이름, 1.x는 원래 열 이름 + 인덱스 이름 없음
  - DataFrame.mean() 등에 문자열 열이 섞이면: 3은 TypeError, 1.x는 숫자 열만 계산
  - groupby().sum()/mean() 등: 3은 문자열 열도 계산(또는 TypeError), 1.x는 숫자 열만(numeric_only=True)
  - type(df) 출력: 3은 <class 'pandas.DataFrame'>, 1.x는 <class 'pandas.core.frame.DataFrame'>
  - 정수 기본 자료형: 브라우저(wasm32)의 NumPy는 int32, elice는 int64 → astype(int)·np.array 정수를 int64로
  - NumPy 스칼라 repr: 2.x는 np.int64(3), 1.x는 3                  → set_printoptions(legacy='1.25')
  - groupby().mean()/median()/var(): 1.x는 정수 열의 결과가 모두 정수면 int64로 되돌린다(4000.0 → 4000)
  - merge(how='outer'): 3은 키를 정렬, 1.x는 왼쪽 표 순서 → 오른쪽에만 있는 키 순서

이 파일은 브라우저 전용이다 (CI는 진짜 pandas 1.1.5를 쓴다).
"""
import functools
import sys

_DONE = set()


def apply():
    """이미 import된 numpy/pandas에 한 번만 적용한다 (몇 번 불러도 안전)."""
    np = sys.modules.get("numpy")
    if np is not None and "numpy" not in _DONE:
        _DONE.add("numpy")
        _patch_numpy(np)
    pd = sys.modules.get("pandas")
    if pd is not None and "pandas" not in _DONE:
        _DONE.add("pandas")
        _patch_pandas(pd)


def warm(code):
    """코드가 쓰는 numpy/pandas를 미리 import해 두고 맞춤을 적용한다 (채점 시간에 import 시간이 섞이지 않게)."""
    code = code or ""
    if "pandas" in code:
        try:
            import pandas  # noqa: F401
        except Exception:
            pass
    if "numpy" in code or "pandas" in code:
        try:
            import numpy  # noqa: F401
        except Exception:
            pass
    apply()


# ---------------------------------------------------------------- NumPy
def _patch_numpy(np):
    try:
        np.set_printoptions(legacy="1.25")
    except Exception:
        pass
    if np.dtype(np.int_).itemsize == 8:
        return  # 64비트 환경이면 맞출 것이 없다
    # wasm32: 파이썬 정수로 만든 배열의 기본 자료형을 int64로 (elice와 같게)
    orig_array = np.array

    def _int64_default(obj, dtype):
        if dtype is int or dtype == "int":
            return np.int64
        return dtype

    @functools.wraps(orig_array)
    def array(obj, *args, **kwargs):
        if "dtype" in kwargs:
            kwargs["dtype"] = _int64_default(obj, kwargs["dtype"])
        elif args:
            args = (_int64_default(obj, args[0]),) + tuple(args[1:])
        res = orig_array(obj, *args, **kwargs)
        if res.dtype == np.int32 and "dtype" not in kwargs and not args and not _is_int32_source(np, obj):
            res = res.astype(np.int64)
        return res

    np.array = array
    for name in ("arange",):
        orig = getattr(np, name)

        def make(orig):
            @functools.wraps(orig)
            def f(*args, **kwargs):
                if kwargs.get("dtype") is int:
                    kwargs["dtype"] = np.int64
                res = orig(*args, **kwargs)
                if res.dtype == np.int32 and "dtype" not in kwargs:
                    res = res.astype(np.int64)
                return res
            return f

        setattr(np, name, make(orig))


def _is_int32_source(np, obj):
    """원래 int32 배열을 감싼 경우(명시적으로 int32를 쓴 경우)는 그대로 둔다."""
    return isinstance(obj, np.ndarray) and obj.dtype == np.int32


# ---------------------------------------------------------------- pandas
def _patch_pandas(pd):
    try:
        pd.set_option("future.infer_string", False)
    except Exception:
        pass
    try:
        pd.Series.__module__ = "pandas.core.series"
        pd.DataFrame.__module__ = "pandas.core.frame"
    except Exception:
        pass

    # value_counts: 결과 이름과 인덱스 이름을 1.x처럼
    orig_svc = pd.Series.value_counts

    @functools.wraps(orig_svc)
    def series_value_counts(self, *args, **kwargs):
        res = orig_svc(self, *args, **kwargs)
        res.name = self.name
        try:
            res.index.name = None
        except Exception:
            pass
        return res

    pd.Series.value_counts = series_value_counts

    if hasattr(pd.DataFrame, "value_counts"):
        orig_dvc = pd.DataFrame.value_counts

        @functools.wraps(orig_dvc)
        def frame_value_counts(self, *args, **kwargs):
            res = orig_dvc(self, *args, **kwargs)
            res.name = None
            return res

        pd.DataFrame.value_counts = frame_value_counts

    # DataFrame 통계: 문자열 열이 섞여 TypeError가 나면 숫자 열만 계산 (1.x의 numeric_only=None 동작)
    for name in ("mean", "median", "std", "var", "sem", "skew", "kurt", "kurtosis", "quantile", "corr", "cov"):
        if hasattr(pd.DataFrame, name):
            setattr(pd.DataFrame, name, _numeric_fallback(getattr(pd.DataFrame, name)))

    # groupby 집계: 1.x는 numeric_only=True가 기본 (문자열 열은 빠진다)
    try:
        from pandas.core.groupby.generic import DataFrameGroupBy, SeriesGroupBy
    except Exception:
        DataFrameGroupBy = SeriesGroupBy = None
    if DataFrameGroupBy is not None:
        for name in ("sum", "mean", "median", "std", "var", "prod", "sem"):
            if hasattr(DataFrameGroupBy, name):
                setattr(DataFrameGroupBy, name, _numeric_default(getattr(DataFrameGroupBy, name)))
        # 정수 열의 mean·median·var 결과가 모두 정수면 int64로 (1.x의 downcast)
        for name in _DOWNCAST:
            setattr(DataFrameGroupBy, name, _frame_downcast(getattr(DataFrameGroupBy, name), pd))
            setattr(SeriesGroupBy, name, _series_downcast(getattr(SeriesGroupBy, name), pd))
        for cls in (DataFrameGroupBy, SeriesGroupBy):
            orig_agg = cls.aggregate
            wrapped = _agg_downcast(orig_agg, pd)
            cls.aggregate = wrapped
            cls.agg = wrapped

    # merge(how='outer')의 행 순서를 1.x처럼
    try:
        import pandas.core.reshape.merge as _mm

        orig_merge = _mm.merge
        new_merge = _merge_outer_order(orig_merge, pd)
        pd.merge = new_merge
        orig_frame_merge = pd.DataFrame.merge

        @functools.wraps(orig_frame_merge)
        def frame_merge(self, right, *args, **kwargs):
            return new_merge(self, right, *args, **kwargs)

        pd.DataFrame.merge = frame_merge
    except Exception:
        pass

    # astype(int) → int64 (wasm32의 기본 정수는 int32)
    try:
        import numpy as np

        if np.dtype(np.int_).itemsize != 8:
            for cls in (pd.Series, pd.DataFrame):
                cls.astype = _astype_int64(cls.astype, np)
    except Exception:
        pass


def _numeric_fallback(orig):
    @functools.wraps(orig)
    def f(self, *args, **kwargs):
        if "numeric_only" in kwargs:
            return orig(self, *args, **kwargs)
        try:
            return orig(self, *args, **kwargs)
        except (TypeError, ValueError):
            return orig(self, *args, numeric_only=True, **kwargs)
    return f


def _numeric_default(orig):
    @functools.wraps(orig)
    def f(self, *args, **kwargs):
        if "numeric_only" not in kwargs and not args:
            kwargs["numeric_only"] = True
        return orig(self, *args, **kwargs)
    return f


def _astype_int64(orig, np):
    def conv(dt):
        if dt is int or dt == "int" or dt is np.int_:
            return "int64"
        return dt

    @functools.wraps(orig)
    def f(self, dtype, *args, **kwargs):
        if isinstance(dtype, dict):
            dtype = {k: conv(v) for k, v in dtype.items()}
        else:
            dtype = conv(dtype)
        return orig(self, dtype, *args, **kwargs)
    return f


# ---------------------------------------------------------------- groupby 정수 되돌림 (pandas 1.x)
_DOWNCAST = ("mean", "median", "var")


def _is_int(dtype):
    return getattr(dtype, "kind", "") in ("i", "u")


def _integral(series):
    try:
        if getattr(series.dtype, "kind", "") != "f" or len(series) == 0:
            return False
        if series.isna().any():
            return False
        return bool((series == series.round()).all())
    except Exception:
        return False


def _source_dtype(gb, col=None):
    obj = getattr(gb, "obj", None)
    if obj is None:
        return None
    if col is None:
        return getattr(obj, "dtype", None)
    try:
        if col in obj.columns:
            return obj[col].dtype
    except Exception:
        pass
    return None


def _downcast_series(gb, res, pd):
    if not _is_int(_source_dtype(gb)):
        return res
    if isinstance(res, pd.Series) and _integral(res):
        return res.astype("int64")
    name = getattr(getattr(gb, "obj", None), "name", None)
    if isinstance(res, pd.DataFrame) and name in res.columns and _integral(res[name]):  # as_index=False
        res = res.copy()
        res[name] = res[name].astype("int64")
    return res


def _downcast_frame_block(gb, res, pd):
    """DataFrameGroupBy 전체 집계: 1.x는 정수 열들을 한 블록으로 계산해, 모두 정수일 때만 int64로 되돌린다."""
    if not isinstance(res, pd.DataFrame):
        return res
    cols = [c for c in res.columns if _is_int(_source_dtype(gb, c)) and getattr(res[c].dtype, "kind", "") == "f"]
    if cols and all(_integral(res[c]) for c in cols):
        res = res.copy()
        for c in cols:
            res[c] = res[c].astype("int64")
    return res


def _series_downcast(orig, pd):
    @functools.wraps(orig)
    def f(self, *args, **kwargs):
        return _downcast_series(self, orig(self, *args, **kwargs), pd)
    return f


def _frame_downcast(orig, pd):
    @functools.wraps(orig)
    def f(self, *args, **kwargs):
        res = orig(self, *args, **kwargs)
        if isinstance(res, pd.Series):  # 예: as_index … 한 열만 남은 경우
            return _downcast_series(self, res, pd)
        return _downcast_frame_block(self, res, pd)
    return f


def _agg_downcast(orig, pd):
    @functools.wraps(orig)
    def f(self, func=None, *args, **kwargs):
        if isinstance(func, str) and func in _DOWNCAST and not args and not kwargs:
            return getattr(self, func)()
        res = orig(self, func, *args, **kwargs)
        try:
            if isinstance(func, (list, tuple)) and isinstance(res, pd.DataFrame):
                res = res.copy()
                for c in res.columns:
                    name = c[-1] if isinstance(c, tuple) else c
                    src = c[0] if isinstance(c, tuple) else None
                    if name in _DOWNCAST:
                        dt = _source_dtype(self, src) if src is not None else _source_dtype(self)
                        if _is_int(dt) and _integral(res[c]):
                            res[c] = res[c].astype("int64")
            elif isinstance(func, dict) and isinstance(res, pd.DataFrame):
                res = res.copy()
                for c in res.columns:
                    col = c[0] if isinstance(c, tuple) else c
                    name = c[-1] if isinstance(c, tuple) else func.get(col)
                    if name in _DOWNCAST and _is_int(_source_dtype(self, col)) and _integral(res[c]):
                        res[c] = res[c].astype("int64")
        except Exception:
            pass
        return res
    return f


# ---------------------------------------------------------------- merge(how='outer') 순서 (pandas 1.x)
def _merge_outer_order(orig, pd):
    @functools.wraps(orig)
    def merge(left, right, how="inner", on=None, left_on=None, right_on=None,
              left_index=False, right_index=False, sort=False, *args, **kwargs):
        res = orig(left, right, how=how, on=on, left_on=left_on, right_on=right_on,
                   left_index=left_index, right_index=right_index, sort=sort, *args, **kwargs)
        if how != "outer" or sort or left_index or right_index:
            return res
        try:
            return _reorder_outer(res, left, right, on, left_on, right_on, pd)
        except Exception:
            return res
    return merge


def _keys(frame, cols):
    return list(zip(*[frame[c].tolist() for c in cols]))


def _reorder_outer(res, left, right, on, left_on, right_on, pd):
    import numpy as np

    def as_list(v):
        return [v] if isinstance(v, str) else list(v)

    if on is None and left_on is None and right_on is None:
        on = [c for c in left.columns if c in right.columns]
    lk = as_list(on if on is not None else left_on)
    rk = as_list(on if on is not None else right_on)
    first_left, first_right = {}, {}
    for i, k in enumerate(_keys(left, lk)):
        first_left.setdefault(k, i)
    for i, k in enumerate(_keys(right, rk)):
        first_right.setdefault(k, i)
    order = []
    res_left = _keys(res, lk)
    res_right = _keys(res, rk)
    big = len(left) + 1
    for kl, kr in zip(res_left, res_right):
        if kl in first_left:
            order.append(first_left[kl])
        elif kr in first_right:
            order.append(big + first_right[kr])
        else:
            return res  # 결측 키 등 — 손대지 않는다
    idx = np.argsort(np.array(order), kind="stable")
    out = res.iloc[idx]
    out.index = pd.RangeIndex(len(out))
    return out
