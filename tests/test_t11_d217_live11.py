"""D217 LIVE, rounds thirteen and fourteen: a try's build may name no image by digest (Docker uses its own copy of a
digest it already has, even with every image fetched again). With a local-only image of this test's own
(``d217-r13-x``), ``FROM``, ``COPY --from`` and ``RUN --mount from=`` by its digest are refused before Docker runs; so is
a small public image pinned by digest (round fourteen: no exception for a digest that is not here). d217 names only,
removed by exact name; Docker listed before and after."""

from __future__ import annotations

import pytest

from test_t11_d217_live import PYB, dk, proxy, untouched, world  # noqa: F401
from test_t11_d217_live3 import drive

pytestmark = [pytest.mark.docker]
q = chr(34)
SLEEP = "    command: [sleep, " + q + "600" + q + "]\n"
LOCAL = "d217-r13-x:latest"
#: hello-world's multi-platform index on Docker Hub, read 11-14 (``docker buildx imagetools inspect hello-world``).
PUBLIC = "hello-world@sha256:cf1b20a0c89a666b6950fecda7ccbc1b1a86520e7c53f908f3a21e79d0d60458"
REFUSED = "This app names an image by an exact fingerprint. BuildBot can't be sure that comes from the registry"


@pytest.fixture
def local(tmp_path):
    d = tmp_path / "d217-r13-x"
    d.mkdir()
    (d / "f.txt").write_text("D217-R13-LOCAL-ONLY", encoding="utf-8")
    (d / "Dockerfile").write_text("FROM scratch\nCOPY f.txt /f.txt\n", encoding="utf-8")
    assert dk("build", "-q", "-t", LOCAL, str(d)).returncode == 0
    yield dk("image", "inspect", "--format", "{{.Id}}", LOCAL).stdout.strip()
    dk("image", "rm", LOCAL)


def test_1_a_build_naming_any_image_by_digest_is_refused_before_docker(world, tmp_path, untouched, local):
    ref = f"d217-r13-x@{local}"
    forms = {
        "FROM a local digest": f"FROM {ref}\n",
        "COPY --from a local digest": f"FROM {PYB}\nCOPY --from={ref} /f.txt /f.txt\nRUN cat /f.txt\n",
        "RUN --mount from= a local digest": f"FROM {PYB}\nRUN --mount=from={ref},target=/m cat /m/f.txt\n",
        "COPY --from a public digest not here": f"FROM {PYB}\nCOPY --from={PUBLIC} /hello /hello\n",
    }
    for i, (what, dockerfile) in enumerate(forms.items()):
        t, link, said, seen = drive(world, tmp_path / f"l{i}", f"d217-r13l{i}", "services:\n  web:\n    build: .\n" + SLEEP,
                                    [["compose", "up", "-d", "--build"]], extra={"Dockerfile": dockerfile})
        t.close()
        line = str(seen[0].get("said") or seen[0].get("output") or "")
        print(f"[d217 live11] (1) {what}: "
              f"{'refused before docker' if 'exit' not in seen[0] else 'exit ' + str(seen[0]['exit'])}: {line[-160:]}",
              flush=True)
        assert "exit" not in seen[0] and REFUSED in line and "D217-R13-LOCAL-ONLY" not in str(seen)
