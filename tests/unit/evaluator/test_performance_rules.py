import textwrap

from karcytics_sdk.evaluator import Mode, Severity, evaluate_repo

from .conftest import PACKAGE


def _perf(repo, source: str, where: str = "analysis/engine.py"):
    relative = f"{PACKAGE}/{where}"
    repo.write(relative, textwrap.dedent(source))
    findings = evaluate_repo(repo.root, modes=[Mode.DESIGN]).findings
    return [(f.rule_id, f.line, f.severity) for f in findings if f.path == relative and f.rule_id.startswith("KS38")]


# ── Numba kernels ────────────────────────────────────────────────────


def test_parallel_numba_kernel_is_a_warning(repo):
    source = """\
        from numba import njit, prange


        @njit(parallel=True, nogil=True, cache=True)
        def double(x):
            for i in prange(len(x)):
                x[i] *= 2
        """
    assert _perf(repo, source) == [("KS380", 4, Severity.WARNING)]


def test_numba_without_cache_or_nogil_is_info(repo):
    source = """\
        import numba as nb


        @nb.njit
        def bare(x):
            return x


        @nb.jit(nopython=True, nogil=True)
        def uncached(x):
            return x
        """
    assert _perf(repo, source) == [
        ("KS381", 4, Severity.INFO),
        ("KS382", 4, Severity.INFO),
        ("KS381", 9, Severity.INFO),
    ]


def test_fully_configured_serial_kernel_is_clean(repo):
    source = """\
        from numba import njit


        @njit(nogil=True, cache=True)
        def double(x, out, lo, hi):
            for i in range(lo, hi):
                out[i] = 2 * x[i]
        """
    assert _perf(repo, source) == []


def test_an_unrelated_decorator_named_njit_is_ignored(repo):
    source = """\
        def njit(**_kw):
            return lambda f: f


        @njit(parallel=True)
        def f(x):
            return x
        """
    assert _perf(repo, source) == []


# ── Fixed-seed noise by position ─────────────────────────────────────


def test_fixed_seed_noise_sized_from_an_input_is_flagged(repo):
    source = """\
        import numpy as np

        SEED = 0


        def dither(data):
            jittered = np.asarray(data, dtype=float).copy()
            rng = np.random.default_rng(SEED)
            jittered += rng.uniform(-0.5, 0.5, size=jittered.shape)
            return jittered


        def inline(values):
            return values + np.random.default_rng(3).normal(0, 1, len(values))
        """
    assert _perf(repo, source) == [("KS383", 9, Severity.WARNING), ("KS383", 14, Severity.WARNING)]


def test_sampling_fixed_sizes_and_passed_in_seeds_are_not_flagged(repo):
    source = """\
        import numpy as np

        SEED = 0
        POINTS = 500


        def thin(rows):
            return np.random.default_rng(SEED).choice(rows, POINTS, replace=False)


        def illustration():
            rng = np.random.default_rng(0)
            return rng.normal(0, 1, 1000)


        def strip(arrays):
            rng = np.random.default_rng(42)
            for arr in arrays:
                pts = arr[:500]
                yield rng.uniform(-0.1, 0.1, size=len(pts))


        def resample(data, seed):
            rng = np.random.default_rng(seed)
            return data + rng.normal(0, 1, data.shape)
        """
    assert _perf(repo, source) == []


def test_noise_in_a_nested_function_is_reported_once(repo):
    source = """\
        import numpy as np


        def outer(data):
            def inner(x):
                return x + np.random.default_rng(0).normal(size=x.shape)

            return inner(data)
        """
    assert _perf(repo, source) == [("KS383", 6, Severity.WARNING)]


# ── Arrays as base64 text ────────────────────────────────────────────


def test_array_bytes_encoded_as_base64_is_flagged(repo):
    source = """\
        import base64
        import io

        import numpy as np


        def encode(array):
            buf = io.BytesIO()
            np.save(buf, array)
            return base64.b64encode(buf.getvalue()).decode("ascii")


        def encode_raw(array):
            return base64.b64encode(array.tobytes())
        """
    assert _perf(repo, source) == [("KS384", 10, Severity.WARNING), ("KS384", 14, Severity.WARNING)]


def test_base64_of_other_data_is_not_flagged(repo):
    source = """\
        import base64
        import json


        def token(payload):
            return base64.b64encode(json.dumps(payload).encode())
        """
    assert _perf(repo, source) == []


# ── Scope ────────────────────────────────────────────────────────────


def test_performance_rules_skip_tests_and_honour_allow(repo):
    repo.write(
        "tests/test_kernel.py",
        "from numba import njit\n\n\n@njit(parallel=True)\ndef k(x):\n    return x\n",
    )
    findings = evaluate_repo(repo.root, modes=[Mode.DESIGN]).findings
    assert not [f for f in findings if f.path == "tests/test_kernel.py" and f.rule_id.startswith("KS38")]

    source = """\
        from numba import njit


        # karcytics: allow KS380 - only ever called from the one worker thread
        @njit(parallel=True, nogil=True, cache=True)
        def k(x):
            return x
        """
    assert _perf(repo, source) == []
