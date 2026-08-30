import re
import textwrap
from functools import cached_property

from visidata import (
    Column,
    ItemColumn,
    Path,
    Sheet,
    VisiData,
    asyncthread,
    date,
    vd,
)

try:
    from visidata import ENTER
except ImportError:
    ENTER = "Enter"

CTRL_R, CTRL_V = "^R", "^V"


vd.option("gs_project", "", "GCP project to bill requests to", replay=True)
vd.option(
    "gs_token",
    "",
    "GCS credentials: google_default, anon, cloud, cache, browser, or a service account json path",
    replay=True,
)
vd.option(
    "gs_endpoint",
    "",
    "alternate GCS endpoint, used for emulators or GCS-compatible services",
    replay=True,
)
vd.option("gs_glob", True, "enable glob-matching for GCS paths", replay=True)
vd.option(
    "gs_version_aware",
    False,
    "show all object generations in a versioned bucket",
    replay=True,
)
vd.option(
    "gs_requester_pays",
    False,
    "make requests against requester-pays buckets",
    replay=True,
)


_GENERATION_RE = re.compile(r"#(\d+)$")


def split_generation(path):
    """Split a trailing "#generation" off *path*.  Return (path, generation-or-None).

    gcsfs appends the generation to the key when listing a versioned bucket, but
    pathlib reads "data.csv#1739..." as having the suffix ".csv#1739...", which
    breaks VisiData's filetype detection.  So the two are kept apart everywhere.
    """
    m = _GENERATION_RE.search(path)
    if not m:
        return path, None
    return path[: m.start()], m.group(1)


class GCSPath(Path):
    """A Path-like object representing a GCS object or prefix."""

    _fs = None

    def __init__(self, path, version_aware=None, generation=None):
        path, path_generation = split_generation(str(path))
        super().__init__(path)
        self.given = path
        self.version_aware = (
            vd.options.gs_version_aware if version_aware is None else version_aware
        )
        self.generation = (
            (generation or path_generation) if self.version_aware else None
        )

    @property
    def fs(self):
        if self._fs is None:
            gcsfs = vd.importExternal("gcsfs")

            kwargs = dict(version_aware=self.version_aware)
            if vd.options.gs_project:
                kwargs["project"] = vd.options.gs_project
            if vd.options.gs_token:
                kwargs["token"] = vd.options.gs_token
            if vd.options.gs_endpoint:
                kwargs["endpoint_url"] = vd.options.gs_endpoint
            if vd.options.gs_requester_pays:
                kwargs["requester_pays"] = vd.options.gs_requester_pays

            self._fs = gcsfs.GCSFileSystem(**kwargs)

        return self._fs

    @fs.setter
    def fs(self, val):
        self._fs = val

    def open(self, mode="r", **kwargs):
        """Open this GCS object, decompressing on the way through if needed."""

        genkwargs = {"generation": self.generation} if self.generation else {}
        fp = self.fs.open(
            self.given, mode="rb" if self.compression else mode, **genkwargs
        )

        if self.compression == "gz":
            import gzip

            return gzip.open(fp, mode, **kwargs)

        if self.compression == "bz2":
            import bz2

            return bz2.open(fp, mode, **kwargs)

        if self.compression in ("xz", "lzma"):
            import lzma

            return lzma.open(fp, mode, **kwargs)

        if self.compression == "zst":
            zstandard = vd.importExternal("zstandard")

            return zstandard.open(fp, mode, **kwargs)

        return fp


class GCSDirSheet(Sheet):
    """A listing of the objects and prefixes under a GCS path.

    Entries can be opened as sheets one at a time or in bulk.
    """

    columns = [
        Column("name", getter=lambda col, row: col.sheet.object_display_name(row)),
        ItemColumn("type"),
        ItemColumn("size", type=int),
        Column(
            "modtime",
            type=date,
            getter=lambda col, row: row.get("mtime") or row.get("updated"),
        ),
        Column("latest", type=bool, getter=lambda col, row: not row.get("timeDeleted")),
        ItemColumn("generation", type=str, width=0),
        ItemColumn("storage_class", "storageClass", width=0),
    ]

    def __init__(self, name, source, version_aware=None):
        super().__init__(name=name, source=source)
        self.rowtype = "files"
        self.nKeys = 1
        self.use_glob_matching = bool(
            vd.options.gs_glob and re.search(r"[*?\[\]]", self.source.given)
        )
        self.version_aware = (
            vd.options.gs_version_aware if version_aware is None else version_aware
        )
        self.fs = source.fs

    @cached_property
    def _display_prefix(self):
        """The source prefix to strip off row names for display."""
        prefix = self.source.given
        for scheme in ("gs://", "gcs://"):
            if prefix.startswith(scheme):
                prefix = prefix[len(scheme) :]
                break
        return prefix.rstrip("/") + "/"

    def object_display_name(self, row):
        """Provide a friendly display name for a GCS entry.

        Listing a single prefix chops that prefix off, so the sheet reads like a
        directory browser.  Glob matches keep their full key, since they can come
        from anywhere under the bucket.  Buckets come back with a trailing slash,
        so that is stripped before the name is split up.
        """
        name, _ = split_generation(row.get("name", "").rstrip("/"))
        if self.use_glob_matching:
            return name
        if name.startswith(self._display_prefix):
            return name[len(self._display_prefix) :]
        return name.rpartition("/")[2]

    def local_filename(self, row):
        """The default local filename to download *row* into."""
        return split_generation(row["name"])[0].rstrip("/").rpartition("/")[2]

    def _listable(self):
        """Whether the source path is something GCS can be asked to list.

        ``gs://`` on its own lists every bucket in the project, but gcsfs raises
        "Required parameter: project" rather than answering exists() for it, so
        that case is recognised by shape instead of by asking.
        """
        if not self.source.given.split("://", 1)[-1].strip("/"):
            return True
        return self.fs.exists(self.source.given)

    def _iterdir(self, path, dir_depth, depth=0):
        """Walk *path*, recursing into prefixes up to *dir_depth* levels deep."""
        for info in self.fs.ls(path, detail=True, versions=self.version_aware):
            yield info
            if info.get("type") == "directory" and depth < dir_depth:
                yield from self._iterdir(info["name"], dir_depth, depth + 1)

    def iterload(self):
        """Delegate to gcsfs to fetch GCS entries.

        Unlike S3, listing every generation is a flag on the listing itself
        rather than an extra request per key, so version-aware mode costs no
        more round trips than the plain one.
        """
        if not (self.use_glob_matching or self._listable()):
            vd.fail(f"unable to open GCS path: {self.source.given}")

        self.column("latest").hide(not self.version_aware)

        if self.use_glob_matching:
            yield from self.fs.glob(str(self.source), detail=True).values()
        else:
            yield from self._iterdir(str(self.source), self.options.dir_depth)

    @asyncthread
    def download(self, rows, savepath):
        """Download objects and prefixes to a local path, recursing as needed."""
        remote_files = [split_generation(row["name"])[0] for row in rows]
        self.fs.get(remote_files, str(savepath), recursive=True)

    def open_rows(self, rows):
        """Open new sheets for the target rows."""
        return (
            vd.openSource(
                GCSPath(
                    "gs://" + split_generation(row["name"])[0],
                    version_aware=self.version_aware,
                    generation=row.get("generation") if row.get("type") == "file" else None,
                )
            )
            for row in rows
        )

    def join_rows(self, rows):
        """Open new sheets for the target rows and concatenate their contents."""
        sheets = list(self.open_rows(rows))
        for sheet in vd.Progress(sheets):
            sheet.reload()

        vd.sync()
        return sheets[0].openJoin(sheets[1:], jointype="append")

    def refresh_path(self, path=None):
        """Clear the gcsfs listing cache for *path* and reload.

        By default, clear the entire cache.
        """
        self.fs.invalidate_cache(path)
        self.reload()

    def toggle_versioning(self):
        """Enable or disable support for GCS object versioning."""
        self.version_aware = not self.version_aware
        vd.status(f"gcs versioning {'enabled' if self.version_aware else 'disabled'}")
        if self.currentThreads:
            vd.debug("cancelling threads before reloading")
            vd.cancelThread(*self.currentThreads)

        self.source = GCSPath(self.source.given, version_aware=self.version_aware)
        self.fs = self.source.fs
        self.reload()


@VisiData.api
def openurl_gs(vd, p, filetype=None):
    """Open a sheet for a GCS path.

    Prefixes get a directory sheet of their own; objects go through VisiData's
    regular ``open_<filetype>`` machinery.
    """

    p = GCSPath(
        str(p.given),
        version_aware=getattr(p, "version_aware", None),
        generation=getattr(p, "generation", None),
    )

    if not p.fs.isfile(p.given):
        return GCSDirSheet(p.base_stem, source=p, version_aware=p.version_aware)

    if not filetype:
        filetype = p.ext or "txt"

    openfunc = getattr(vd, f"open_{filetype.lower()}", None)
    if not openfunc:
        vd.warning(f"no loader found for {filetype} files, falling back to txt")
        filetype = "txt"
        openfunc = vd.open_txt

    vs = openfunc(p)
    vd.status(
        f"opening {p.given} as {filetype} (generation: {p.generation or 'latest'})"
    )
    return vs


@VisiData.api
def openurl_gcs(vd, p, filetype=None):
    """gcsfs accepts gcs:// as an alias for gs://, so VisiData should too."""
    return vd.openurl_gs(p, filetype=filetype)


GCSDirSheet.addCommand(
    ENTER,
    "gcs-open-row",
    "vd.push(next(sheet.open_rows([cursorRow])))",
    "open the current GCS entry",
)
GCSDirSheet.addCommand(
    "g" + ENTER,
    "gcs-open-rows",
    "for vs in sheet.open_rows(selectedRows): vd.push(vs)",
    "open all selected GCS entries",
)
GCSDirSheet.addCommand(
    "z" + CTRL_R,
    "gcs-refresh-sheet",
    "sheet.refresh_path(str(sheet.source))",
    "clear the gcsfs cache for this path, then reload",
)
GCSDirSheet.addCommand(
    "gz" + CTRL_R,
    "gcs-refresh-sheet-all",
    "sheet.refresh_path()",
    "clear the entire gcsfs cache, then reload",
)
GCSDirSheet.addCommand(
    CTRL_V,
    "gcs-toggle-versioning",
    "sheet.toggle_versioning()",
    "enable/disable support for GCS object versioning",
)
GCSDirSheet.addCommand(
    "&",
    "gcs-join-rows",
    "vd.push(sheet.join_rows(selectedRows))",
    "open and join sheets for selected GCS entries",
)
GCSDirSheet.addCommand(
    "gx",
    "gcs-download-rows",
    textwrap.dedent(
        """
        savepath = inputPath("download selected rows to: ", value=".")
        sheet.download(selectedRows, savepath)
    """
    ),
    "download selected objects and prefixes",
)
GCSDirSheet.addCommand(
    "x",
    "gcs-download-row",
    textwrap.dedent(
        """
        savepath = inputPath("download to: ", value=sheet.local_filename(cursorRow))
        sheet.download([cursorRow], savepath)
    """
    ),
    "download the object or prefix in the cursor row",
)

vd.addMenuItems(
    """
    File > Google Cloud Storage > Toggle versioning > gcs-toggle-versioning
    File > Google Cloud Storage > Refresh current path > gcs-refresh-sheet
    File > Google Cloud Storage > Refresh all > gcs-refresh-sheet-all
    Row > Google Cloud Storage > Download current row > gcs-download-row
    Row > Google Cloud Storage > Download selected rows > gcs-download-rows
    Data > Google Cloud Storage > Join selected rows > gcs-join-rows
"""
)

vd.addGlobals(GCSDirSheet=GCSDirSheet, GCSPath=GCSPath)
