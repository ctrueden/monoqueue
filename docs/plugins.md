# Writing plugins

Any Python package can extend monoqueue, by declaring
[entry points](https://packaging.python.org/en/latest/specifications/entry-points/).
Monoqueue's own sources and its [agent](agent.md) plugin work the same way:
see `pyproject.toml` and `monoqueue/agent/plugin.py`.

This interface is provisional: it may still change in minor releases.

Install the package into the same environment as monoqueue, e.g. with
`uv tool install monoqueue --with my-monoqueue-stuff`.

## Sources

A source is a function that reports action items. Its entry point, in the
`monoqueue.sources` group, is named for the `handler` it provides:

```toml
[project.entry-points."monoqueue.sources"]
zulip = "my_package:update"
```

```python
def update(source, config):
    for topic in fetch_topics(config["url"], config["key"]):
        source.put(
            topic.url,
            {
                "title": topic.name,
                "created": "2026-12-01T09:00:00Z",
                "updated": "2026-12-28T17:30:00Z",
                "zulip": {"stream": topic.stream},  # For use in rules.
            },
        )
```

* `config` holds the source's settings from `sources.conf` and
  `secrets.conf`, all strings, plus `source`, the name of its section.
* `source.put(url, data, weak=False)` reports an item. The URL identifies
  it: items of several sources with the same URL become one. With `weak`,
  the data only annotates an item that another source reports.
* Optional fields with a meaning to monoqueue are `title`, `description`,
  `created`, `updated`, `start`, `due`, `link` (the URL to open, if not the
  item's own), and `public` (True only if anyone can read the item's page;
  leave it out if unsure). Keep others under a key of your own, as above.
* `source.progress` is None, or a function to call with True now and then
  during a long update, and with None at its end.
* To fail, raise an exception. The queue keeps the source's items from its
  last success, and an alert appears in the queue.

It is used once a section of `sources.conf` names it:

```ini
[my-chat]
handler = zulip
url = https://chat.example.org
```

### Readers

Items hold only what is useful for ranking them. For `mq read` to get the full
text of a page, e.g. a whole conversation, declare a second function, in the
`monoqueue.readers` group, with the same name as the source:

```toml
[project.entry-points."monoqueue.readers"]
zulip = "my_package:read"
```

```python
def read(url, config):
    if not url.startswith(config["url"]):
        return None  # Not one of ours.
    return fetch_text(url, config["key"])
```

It gets the same `config`, and must not change anything. Take care to send
credentials nowhere but to the source itself.

## Commands and actions

A plugin is a subclass of `monoqueue.plugins.Plugin`, whose entry point is
in the `monoqueue.plugins` group:

```toml
[project.entry-points."monoqueue.plugins"]
shout = "my_package:ShoutPlugin"
```

```python
from monoqueue import Monoqueue
from monoqueue.plugins import Action, Command, Plugin


class ShoutPlugin(Plugin):
    def commands(self):
        return {"shout": Command(self.shout, "list action items loudly")}

    def shout(self, args):
        mq = Monoqueue(self.config)
        mq.load()
        for url in mq.query(*args):
            print(mq.title(url).upper())

    def actions(self):
        return [
            Action("sS", "(S)hout", lambda ui: ui.show(ui.mq.title(ui.url).upper()))
        ]

    def notes(self, mq, url):
        return ["LOUD!"] if mq.title(url).isupper() else []
```

* `commands` adds commands to `mq`.
* `actions` adds keys to `mq ui`. Each is given a `monoqueue.plugins.Context`,
  with the queue (`mq`), the current item (`url`), and methods to `show` a
  message, `jump_to` an item, `run` an interactive program, or leave the
  interface for the plain terminal while `suspended`.
* `notes` adds lines about an item to `mq ui`.
* `self.config.section("shout")` has the plugin's settings, if it has a
  `[shout]` section in `settings.conf`.

It is used once enabled in `settings.conf`:

```ini
[plugins]
enable = shout
```

Built-in commands and keys cannot be replaced. When plugins want the same
one, the first in `enable` gets it, with a warning about the others.

To remember something about an item, call `mq.annotate(url, key, value)`,
then `mq.save_metadata()`. Rules can use it, as `meta/<key>`.
