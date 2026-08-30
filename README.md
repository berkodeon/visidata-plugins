# visidata-plugins

Plugins I've written for [VisiData](https://www.visidata.org/). Each one is a single
Python module that registers itself on import — nothing here needs packaging, and
nothing depends on anything else in this repo.

They're meant to be installed with [vdpm](https://github.com/berkodeon/vdpm), but
they're ordinary VisiData plugins: dropping a file into `~/.visidata/plugins/` and
adding an import line to `.visidatarc` works just as well.

## gcs

Opens Google Cloud Storage paths. `gs://bucket/some/prefix/` gives you a listing
you can browse like a directory; hitting enter on an object opens it as a sheet
using whatever loader matches its extension, decompressing `.gz`/`.bz2`/`.xz`/`.zst`
on the way through. Glob patterns work, you can download or join rows without
leaving the sheet, and on versioned buckets you can list every generation of an
object and open an old one.

It's the `gs://` counterpart to VisiData's built-in S3 loader, and it needs
[gcsfs](https://gcsfs.readthedocs.io/):

    pip install gcsfs

### Installing

    vdpm install gcs --source https://raw.githubusercontent.com/berkodeon/visidata-plugins/refs/heads/main/gcs.py
    vdpm enable gcs

Or by hand:

    curl -o ~/.visidata/plugins/gcs.py \
      https://raw.githubusercontent.com/berkodeon/visidata-plugins/refs/heads/main/gcs.py
    echo 'import plugins.gcs' >> ~/.visidatarc

### Using it

    vd gs://                               # browse every bucket in the project
    vd gs://my-bucket/                     # browse a bucket
    vd gs://my-bucket/exports/2026-08/     # browse a prefix
    vd 'gs://my-bucket/exports/**/*.csv'   # glob
    vd gs://my-bucket/events.json.gz       # open one object

Inside a GCS listing sheet:

| key        | what it does                                     |
| ---------- | ------------------------------------------------ |
| `Enter`    | open the object or prefix under the cursor       |
| `gEnter`   | open every selected row in its own sheet         |
| `x`        | download the row under the cursor                |
| `gx`       | download the selected rows                       |
| `&`        | open the selected rows and append them together  |
| `Ctrl+V`   | toggle listing of object generations             |
| `zCtrl+R`  | drop the cached listing for this path and reload |
| `gzCtrl+R` | drop the entire gcsfs cache and reload           |

Set `dir_depth` if you want the listing to recurse into prefixes.

### A worked example

Landsat imagery lives in a public bucket, so this runs without any GCP account
at all:

    vd --gs-token=anon gs://gcp-public-data-landsat/LC08/01/044/034/

You get a sheet of prefixes, one per scene. Press `Enter` on the first one and
you land in a listing of the actual objects:

    name                                              type  size      modtime
    LC08_L1GT_044034_20130330_20170310_01_T2_ANG.txt  file  116996    2017-09-08 08:51:53+00:00
    LC08_L1GT_044034_20130330_20170310_01_T2_B1.TIF   file  69480996  2017-09-08 08:54:55+00:00
    LC08_L1GT_044034_20130330_20170310_01_T2_B10.TIF  file  46156478  2017-09-08 09:02:30+00:00

Names are shown relative to the prefix you opened, not as full keys. `Enter` on
the `.txt` opens it as a text sheet; `x` downloads it to the current directory.

Widen your view with `Shift+O` → set `dir_depth` to `1` → `Ctrl+R`, and the
listing recurses one level into each prefix instead of stopping at the top.

Globbing gives you a flat result set instead of a tree, and there the full key
is shown, since matches can come from anywhere in the bucket:

    vd --gs-token=anon 'gs://gcp-public-data-landsat/LC08/01/044/034/*_T2'

To stitch several objects into one sheet, select the rows you want with `s`,
then press `&`. Each is opened and appended, so two CSVs with the same columns
come back as a single sheet.

On your own buckets, drop `--gs-token=anon` — Application Default Credentials
are picked up automatically:

    vd gs://my-bucket/exports/2026-08/

### Object versions

On a bucket with versioning turned on, `Ctrl+V` switches the listing from
current objects to every generation:

    name       size  modtime                    latest  generation
    f.csv      12    2026-08-30 11:04:18+00:00  True    1756551858000123
    f.csv      12    2026-08-30 11:02:41+00:00  False   1756551761000456

`Enter` on a row with `latest = False` opens that specific generation rather
than the live object, and the status line names the generation it used. Press
`Ctrl+V` again to go back to the plain listing.

Unlike S3, listing versions here is a flag on the listing request rather than a
lookup per object, so turning it on costs no extra round trips.

### Credentials

gcsfs uses Application Default Credentials, so if `gcloud auth application-default
login` works you're already done. Otherwise `--gs-token` takes `anon` for public
buckets, `cloud` for metadata-server credentials on GCE/GKE, or a path to a service
account JSON file. `--gs-project` sets the billing project, `--gs-endpoint` points
at an emulator, and `--gs-requester-pays` does what it says. All of them are also
settable from `.visidatarc` in the usual way.

Bare `gs://` is the one path that needs a project, since it lists buckets rather
than objects. It's normally inferred from your credentials; set `--gs-project`
if it isn't, and note that `--gs-token=anon` can't list buckets at all — GCS
denies `storage.buckets.list` to anonymous callers. Anonymous access works fine
once you name a bucket.

## vdpm

Points `System > Plugins Sheet` at [vdpm](https://github.com/berkodeon/vdpm).
VisiData's own plugins sheet only lists plugins installed as pip entry points,
so it shows nothing for anything vdpm put in `~/.visidata/plugins` — this hands
the terminal over to `vdpm interactive` instead, and picks VisiData back up when
you quit it.

    vdpm install vdpm --source https://raw.githubusercontent.com/berkodeon/visidata-plugins/refs/heads/main/vdpm.py
    vdpm enable vdpm

It also needs the `vdpm` binary on PATH:

    cargo install --git https://github.com/berkodeon/vdpm

If you're working from a local build instead, point `vdpm_cmd` at it:

    vd --vdpm-cmd=/path/to/vdpm

Note that vdpm regenerates `.visidatarc` from its own registry, so that option
won't survive being set there — putting the binary on PATH avoids the problem.

Anything you enable or disable applies the next time VisiData starts. A running
process can't unload a plugin that has already registered its commands and
options, so there's no way to make it live.

## License

Apache 2.0. See [LICENSE](LICENSE).
