"""What programs do with files. Every line of ``STEPS`` runs in a folder ``d`` of its own, which
has a file ``f`` and a folder ``dir`` with a file ``x``. test_files.py runs them in the usual
Python and in a build."""

import errno
import glob
import os
import pathlib
import shutil
import tempfile

STEPS = '''
with_fd(O_WRONLY, lambda h: os.read(h, 1))
with_fd(O_RDONLY, lambda h: os.write(h, b"x"))
os.open(f"{d}/dir", O_WRONLY)
os.open(f"{d}/dir", O_RDONLY | O_CREAT)
os.open(f"{d}/no", O_RDONLY)
os.open(f"{f}/x", O_RDONLY)
os.open(f"{f}/x", O_RDWR | O_CREAT)
os.open(f"{f}/", O_RDONLY)
os.open(f"{d}/no/", O_RDWR | O_CREAT)
os.open(f"{d}/no/x", O_RDWR | O_CREAT)
os.open(f, O_RDWR | O_CREAT | os.O_EXCL)
os.open(f, O_RDONLY | os.O_DIRECTORY)
os.open("", O_RDONLY)
os.stat("")
os.mkdir("")
with_fd(O_RDONLY, lambda h: os.read(h, 1), f"{d}/dir")
with_fd(O_RDWR, lambda h: (os.lseek(h, 0, 2), os.lseek(h, -2, 1), os.read(h, 9), os.lseek(h, 2, 0), os.read(h, 1)))
with_fd(O_RDWR, lambda h: os.lseek(h, -1, 0))
with_fd(O_RDWR, lambda h: os.lseek(h, 0, 9))
with_fd(O_RDWR, lambda h: (os.lseek(h, 8, 0), os.write(h, b"z"))), read(f)
open(f, "w").close(), os.path.getsize(f)
os.truncate(f, 8), read(f)
os.truncate(f, 1), os.truncate(f, 3), read(f)
os.truncate(f"{d}/dir", 0)
os.truncate(f"{d}/no", 0)
with_fd(O_RDONLY, lambda h: os.ftruncate(h, 0))
with_fd(O_RDWR | os.O_APPEND, lambda h: (os.write(h, b"c"), os.lseek(h, 0, 1), os.lseek(h, 0, 0), os.read(h, 9)))
with_fd(O_RDONLY, lambda h: (os.pread(h, 2, 1), os.read(h, 1)))
with_fd(O_RDWR, lambda h: (os.pwrite(h, b"X", 1), os.read(h, 3)))
with_fd(O_RDWR, lambda h: os.pread(h, 2, -1))
with_fd(O_RDONLY, lambda h: os.pwrite(h, b"X", 1))
with_fd(O_RDONLY, lambda h: os.readv(h, [bytearray(2), bytearray(9)]))
with_fd(O_RDWR, lambda h: os.writev(h, [b"a", b"bc"])), read(f)
os.read(closed(), 1)
os.close(closed())
os.dup(closed())
os.fstat(closed())
os.dup2(closed(), 9)
dup2(f, f"{d}/dir/x")
with_fd(O_RDONLY, lambda h: os.dup2(h, h) == h)
with_fd(O_RDONLY, lambda h: (os.dup2(h, 900), os.read(900, 2), os.read(h, 2), os.close(900)))
os.mkdir(f"{d}/dir")
os.mkdir(f)
os.mkdir(f"{d}/no/x")
os.mkdir(f"{f}/x")
os.mkdir(f"{d}/q/"), os.path.isdir(f"{d}/q")
os.makedirs(f"{d}/m/n/o"), os.makedirs(f"{d}/m/n/o", exist_ok=True), os.listdir(f"{d}/m")
os.makedirs(f"{d}/dir")
os.rmdir(f"{d}/dir")
os.rmdir(f"{d}/dir/.")
os.rmdir(f)
os.rmdir(f"{d}/no")
os.unlink(f"{d}/dir")
os.unlink(f"{d}/no")
os.unlink(f"{f}/x")
os.unlink(f"{f}/")
os.listdir(f)
os.listdir(f"{d}/no")
sorted((e.name, e.is_dir(), e.is_file(), e.is_symlink()) for e in os.scandir(d))
[e.inode() == e.stat().st_ino == os.stat(e.path).st_ino for e in os.scandir(d)]
len({os.stat(path).st_ino for path in (d, f, f"{d}/dir", f"{d}/dir/x")})
sorted((a[len(d):], sorted(b), sorted(c)) for a, b, c in os.walk(d))
sorted(path[len(d):] for path in glob.glob(f"{d}/**/*", recursive=True))
os.path.isdir("/"), "tmp" in os.listdir("/"), os.path.isdir("/tmp"), os.path.ismount("/")
os.rename(f"{d}/no", f"{d}/no2")
os.rename(f, f"{d}/no/x")
os.rename(f"{d}/dir", f"{f}/x")
os.rename(f, f), read(f)
os.rename(f, f"{d}/r/")
os.rename(f"{f}/", f"{d}/r")
os.rename(f"{d}/dir", f"{d}/r/"), os.listdir(f"{d}/r")
os.readlink(f)
os.readlink(f"{d}/no")
os.path.islink(f)
os.path.realpath(f"{d}/dir/../f") == os.path.realpath(f)
[os.access(f, mode) for mode in (os.F_OK, os.R_OK, os.X_OK)]
os.access(f"{d}/no", os.F_OK), os.access(f"{d}/dir", os.X_OK), os.access(f"{f}/", os.F_OK)
os.chmod(f, 0o640), oct(os.stat(f).st_mode)
os.chmod(f"{d}/no", 0o600)
with_fd(O_RDWR, lambda h: os.fchmod(h, 0o604)), oct(os.stat(f).st_mode)
oct(os.stat(f).st_mode), oct(os.stat(f"{d}/dir").st_mode)
os.utime(f, (5, 6)), os.stat(f).st_atime, os.stat(f).st_mtime
os.utime(f, ns=(5000, 6000)), os.stat(f).st_mtime_ns
os.utime(f"{d}/no")
os.utime(f)
os.utime(f, (5, 6)), open(f, "a").write("x"), os.stat(f).st_mtime > 6
os.chdir(d), os.path.samefile(os.getcwd(), d), os.path.exists("f"), os.listdir("dir"), read("dir/../f")
os.chdir(d), os.chdir("dir"), os.listdir(), os.chdir(".."), sorted(os.listdir()), os.path.abspath("f") == os.path.realpath(f)
with_fd(O_RDONLY, os.fchdir, d), os.path.exists("f")
with_fd(O_RDONLY, os.fchdir)
os.chdir(f)
os.chdir(f"{d}/no")
os.chdir("/"), os.getcwd()
with_fd(O_RDWR, os.fsync)
with_fd(O_RDWR, os.fdatasync)
os.fsync(closed())
with_fd(O_RDONLY, os.isatty)
with_fd(O_RDONLY, os.get_blocking)
with_fd(O_RDONLY, lambda h: (os.get_inheritable(h), os.set_inheritable(h, True), os.get_inheritable(h)))
with_fd(O_RDONLY, lambda h: os.get_inheritable(os.dup(h)))
os.path.getsize(f), os.stat(f).st_nlink
os.stat(f"{f}/x")
os.stat(f"{f}/")
os.path.lexists(f"{d}/no")
open(f, "w", encoding="utf-8").write("가\\nb"), open(f, encoding="utf-8").read(), open(f, "rb").readlines()
with_file(f, "r+", lambda s: (s.read(1), s.seek(0), s.write("zz"), s.seek(0), s.read()))
open(f, "x")
with_file(f, "a+", lambda s: (s.tell(), s.write("q"), s.seek(0), s.read()))
shutil.copytree(f"{d}/dir", f"{d}/copy") and os.listdir(f"{d}/copy")
shutil.copy2(f, f"{d}/c"), read(f"{d}/c"), os.stat(f).st_mtime == os.stat(f"{d}/c").st_mtime
shutil.copyfile(f, f)
shutil.move(f"{d}/dir", f"{d}/moved"), os.listdir(f"{d}/moved"), os.path.exists(f"{d}/dir")
shutil.move(f, f"{d}/dir"), sorted(os.listdir(f"{d}/dir"))
shutil.rmtree(f"{d}/dir"), os.path.exists(f"{d}/dir")
shutil.rmtree(f"{d}/no")
with_fd(O_RDWR, lambda h: (os.unlink(f), os.read(h, 2), os.fstat(h).st_size, os.fstat(h).st_nlink))
with_fd(O_RDONLY, lambda h: (os.unlink(f), write(f, b"two"), os.read(h, 9), read(f)))
with_fd(O_RDWR, lambda h: (os.lseek(h, 4, 0), open(f, "wb").close(), os.read(h, 9), os.write(h, b"z"), read(f)))
many(f, 200)
lowest(f)
made(tempfile.mkstemp(dir=d))
with_file(tempfile.NamedTemporaryFile(dir=d), None, lambda s: (s.write(b"ab"), s.flush(), os.path.getsize(s.name)))
with_file(tempfile.SpooledTemporaryFile(max_size=10), None, lambda s: (s.write(b"a" * 50), s.seek(0), len(s.read())))
pathlib.Path(f).rename(f"{d}/p").name, pathlib.Path(f).touch(), pathlib.Path(f).read_bytes(), pathlib.Path(f).unlink()
pathlib.Path(d, "no").unlink(missing_ok=True), pathlib.Path(d, "no").exists()
with_fd(O_RDONLY, lambda h: (os.stat("x", dir_fd=h).st_size, os.mkdir("sub", dir_fd=h), sorted(os.listdir(h))), f"{d}/dir")
with_fd(O_RDONLY, lambda h: (os.rename("x", "y", src_dir_fd=h, dst_dir_fd=h), os.unlink("y", dir_fd=h), os.listdir(h)), f"{d}/dir")
with_fd(O_RDONLY, lambda h: os.stat("x", dir_fd=h))
with_fd(O_RDONLY, lambda h: os.open("x", O_RDONLY, dir_fd=h))
with_fd(O_RDONLY, lambda h: os.mkdir("x", dir_fd=h))
with_fd(O_RDONLY, lambda h: os.unlink("x", dir_fd=h))
os.stat("x", dir_fd=999)
write(f"{d}/big", b"z" * 3000000), os.path.getsize(f"{d}/big")
with_file(f, "r", lambda s: (s.readable(), s.writable(), s.seekable()))
os.path.samefile(f, f"{d}/dir/../f"), os.path.samefile(f, f"{d}/dir")
with_fd(O_RDONLY, os.fdopen, f"{d}/dir")
'''.strip().splitlines()


def write(path, data=b"abcdef"):
    with open(path, "wb") as file:
        file.write(data)


def read(path):
    with open(path, "rb") as file:
        return file.read()


def attempt(step):
    start = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
        f = f"{d}/f"
        write(f)
        os.mkdir(f"{d}/dir")
        write(f"{d}/dir/x")

        def with_fd(flags, use, path=f):
            number = os.open(path, flags)
            try:
                return use(number)
            finally:
                os.close(number)

        def with_file(file, mode, use):
            with open(file, mode, encoding="latin-1") if mode else file as opened:
                return use(opened)

        def closed():
            return with_fd(os.O_RDONLY, lambda number: number)

        def dup2(one, two):
            a, b = os.open(one, os.O_RDONLY), os.open(two, os.O_RDONLY)
            found = [os.read(a, 1), os.dup2(a, b) == b, os.read(b, 1)]
            os.close(a)
            found.append(os.read(b, 1))
            os.close(b)
            return found

        def many(path, count):
            numbers = [os.open(path, os.O_RDONLY) for _ in range(count)]
            for number in numbers:
                os.close(number)
            return len(set(numbers))

        def lowest(path):
            a, b = os.open(path, os.O_RDONLY), os.open(path, os.O_RDONLY)
            os.close(a)
            again = os.open(path, os.O_RDONLY)
            os.close(again)
            os.close(b)
            return again == a

        def made(found):
            os.write(found[0], b"x")
            os.close(found[0])
            return os.path.getsize(found[1])

        names = {name: getattr(os, name) for name in ("O_RDONLY", "O_WRONLY", "O_RDWR", "O_CREAT")}
        try:
            result = eval(step, {**globals(), **locals(), **names})
        except OSError as error:
            result = type(error).__name__, errno.errorcode.get(error.errno, error.errno)
        except Exception as error:
            result = type(error).__name__, str(error)
        finally:
            os.chdir(start)
        return repr(result).replace(d, "D")


def run(x):
    return repr([attempt(step) for step in STEPS])
