import pytest

from scripts import db_archive as archive


def test_only_verified_compressed_generation_is_copied(tmp_path):
    local = tmp_path / "weekly-example"
    local.mkdir()
    mirror = tmp_path / "mirror"
    mirror.mkdir()
    data = local / "database.zip"
    data.write_bytes(b"compressed fixture")
    (local / "other").write_text("unrelated")
    with pytest.raises(ValueError):
        archive.publish(local, mirror)
    (local / "verified.sha256").write_text(archive.fingerprint(data))
    archive.publish(local, mirror)
    copy = mirror / local.name
    assert {p.name for p in copy.iterdir()} == {"verified.sha256", "database.zip"}
    with pytest.raises(FileExistsError):
        archive.publish(local, mirror)
    (copy / data.name).write_bytes(b"corruption")
    with pytest.raises(ValueError):
        archive.check_archive(copy)


def test_no_export_while_old_table_is_frozen(monkeypatch):
    monkeypatch.setattr(archive, "run", lambda *args: b"f\n")
    with pytest.raises(ValueError):
        archive.audit({}, "test")


def test_no_inherited_connection_credentials(monkeypatch):
    for name in ("PGHOST", "PGUSER", "PGPASSWORD", "PGSERVICE", "PGDATABASE", "PGOPTIONS"):
        monkeypatch.setenv(name, "test")
        assert name not in archive.clean_env()


def test_requires_verified_read_only_postgres_session(tmp_path):
    cert = tmp_path / "cert"
    cert.write_text("fixture")
    uri = "postgresql://postgres.example:[YOUR-PASSWORD]@test.pooler.supabase.com:5432/postgres"
    env = archive.connection("  " + uri + "  ", "test", cert)
    assert env["PGSSLMODE"] == "verify-full"
    assert env["PGSSLROOTCERT"] == str(cert.resolve())
    assert "default_transaction_read_only=on" in env["PGOPTIONS"]
    for invalid in [uri + "?sslmode=disable", uri.replace("5432", "6543"),
                    uri.replace("postgres.example", "other"), uri.replace("[YOUR-PASSWORD]", "embedded")]:
        with pytest.raises(ValueError):
            archive.connection(invalid, "test", cert)


def test_drive_and_independent_download(tmp_path, monkeypatch):
    local = tmp_path / "Backups"
    cloud = tmp_path / "CloudStorage"
    monkeypatch.setattr(archive, "LOCAL", local)
    monkeypatch.setattr(archive, "CLOUD", cloud)
    (cloud / "GoogleDrive-test" / "マイドライブ").mkdir(parents=True)
    dest = archive.drive_folder()
    assert dest.parent.name == "マイドライブ"
    generation = local / "weekly-test"
    generation.mkdir(parents=True)
    data = generation / "database.zip"
    data.write_bytes(b"fixture")
    (generation / "verified.sha256").write_text(archive.fingerprint(data))
    archive.publish(generation, dest)
    downloaded = tmp_path / "downloaded"
    archive.shutil.copytree(generation, downloaded)
    archive.compare(generation, downloaded)
    for wrong in [generation, dest / generation.name, local]:
        with pytest.raises(ValueError):
            archive.compare(generation, wrong)
    (cloud / "GoogleDrive-test2" / "My Drive").mkdir(parents=True)
    with pytest.raises(ValueError):
        archive.drive_folder()


@pytest.mark.parametrize("table", ["legislators", "kokkai_meetings", "kokkai_speeches", "kokkai_question_group_meta"])
def test_empty_key_table_stops_backup(table):
    counts = {"public." + t: ["1|digest"] for t in
              ("legislators", "kokkai_meetings", "kokkai_speeches", "kokkai_question_group_meta")}
    counts["public." + table] = ["0|digest"]
    with pytest.raises(ValueError):
        archive.show_counts(counts)


def test_restore_roles_and_permissions(monkeypatch, tmp_path):
    from contextlib import contextmanager

    @contextmanager
    def cluster(*args, **kwargs):
        yield tmp_path, {}

    def setup(cmd, env, sql):
        assert b"create role postgres nologin" in sql
        assert b"create role supabase_admin nologin" in sql
        assert b"grant postgres, supabase_admin to verify_owner" in sql
        raise InterruptedError

    monkeypatch.setattr(archive, "isolated_cluster", cluster)
    monkeypatch.setattr(archive, "check_archive", lambda path: path)
    monkeypatch.setattr(archive, "run", setup)
    with pytest.raises(InterruptedError):
        archive.verify(tmp_path)


@pytest.mark.parametrize("cleanup", [False, True])
def test_cleanup_only_selects_current_workdir(monkeypatch, tmp_path, cleanup):
    from unittest.mock import Mock

    earlier = tmp_path / "earlier"
    earlier.mkdir()
    monkeypatch.chdir(tmp_path)
    work = archive.Path("ushigaa-verify-current")
    work.mkdir()
    monkeypatch.setattr(archive.tempfile, "mkdtemp", lambda **kwargs: str(work))
    monkeypatch.setattr(archive, "run", Mock())
    remove = Mock()
    monkeypatch.setattr(archive.shutil, "rmtree", remove)
    monkeypatch.setattr(archive, "private", lambda _: archive.Path("."))
    with pytest.raises(InterruptedError):
        with archive.isolated_cluster(tmp_path, cleanup=cleanup):
            raise InterruptedError
    if cleanup:
        remove.assert_called_once_with(work)
    else:
        remove.assert_not_called()
    assert earlier.exists()


@pytest.mark.parametrize("metadata", [
    [["public.unreviewed"]],
    [["public.kokkai_speeches", "member_review.history", "public.kokkai_question_groups"],
     [], ["public.kokkai_speeches|unexpected_field"]],
])
def test_unreviewed_schema_aborts(monkeypatch, metadata):
    responses = iter([["t"], *metadata])
    monkeypatch.setattr(archive, "run", lambda *args: "\n".join(next(responses)).encode())
    with pytest.raises(ValueError, match="Unreviewed"):
        archive.audit({}, "test")


@pytest.mark.parametrize("failure", [None, InterruptedError, KeyboardInterrupt])
def test_secret_input_clears_clipboard(monkeypatch, failure):
    from unittest.mock import Mock

    clear = Mock()
    monkeypatch.setattr(archive, "run", clear)
    monkeypatch.setattr(archive, "hidden", Mock(return_value="fixture", side_effect=failure))
    if failure:
        with pytest.raises(failure):
            archive.paste_secret("test")
    else:
        assert archive.paste_secret("test") == "fixture"
    clear.assert_called_once_with(["/usr/bin/pbcopy"], archive.clean_env(), b"")
