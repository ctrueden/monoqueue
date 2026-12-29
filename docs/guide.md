# Using monoqueue in the real world

The [README](../README.md) describes what each part of monoqueue does.
This guide explains why it works that way, and how to use it day to day.

## The problem

If you maintain software or support its users, work reaches you through many
channels: GitHub issues, review requests, forum topics, email, and the browser
tabs you left open so as not to forget something. Each channel has its own
list, sorted its own way, and none of them knows about the others. So before
doing any work, you must check them all, and decide again what matters most.

The usual remedy is one more list, such as a project board, which you fill in
by hand. But keeping it current is itself work, so it can end up costing more
time and attention and focus than it marshals.

Monoqueue takes a different approach:

* **It gathers, so you don't file.** Items come from the places where work
  already accumulates, using signals you already give there: a star, a
  bookmark, an open tab, an assignment.
* **It decides once.** You define what matters to you using scoring rules,
  rather than weighing each item anew every time you see it.
* **It shows one item at a time.** You start from the top, and stop when you
  run out of time. The queue need not ever be empty.

## One item per URL

Every action item is identified by a URL. That is what lets such different
channels share one queue: nearly anything you might need to act on has a URL,
or can be given one.

It also removes duplicates. A GitHub issue may reach you as a search result, a
notification, an email, and an open tab, but these are all the same work, so
monoqueue merges them into one item. Rules can see the data from every source,
so an issue that is assigned to you *and* open in a tab can outrank one that is
merely assigned.

The practical consequence is that you need not worry about overlap. Star the
email, leave the tab open, bookmark the page: whichever is easiest at the time.

## Choosing sources

The sources fall into three groups, according to how items get into them.

**Things you flagged yourself.** These are commitments, and usually deserve a
high score.

Source            | How to add an item      | How to finish it
------------------|-------------------------|------------------
Firefox bookmarks | Bookmark into a folder  | Delete the bookmark
Firefox tabs      | Leave the tab open      | Close the tab
Email (IMAP)      | Star the message        | Remove the star
CalDAV tasks      | Create a task           | Complete the task

The email row assumes `search = FLAGGED`, which is recommended: an entire inbox
is mostly not action items. Tabs are the weakest signal of the four, since many
are just leftovers, so score them low and use `exclude` freely.

**Things others asked of you.** GitHub notifications cover mentions, review
requests and assignments. Someone is waiting, but you did not choose these.

**Things in your area of responsibility.** The GitHub source fetches every open
issue and PR of the organizations and users you name, and the Discourse source
every topic matching a search. These can number in the thousands, and you will
not finish them. They are here so that the ones mattering most rise to the top.

Start with one source from the first group and one from the third. Add others
once the order of the queue makes sense to you.

### What about email?

Much email is only a pointer to work that lives elsewhere, such as a GitHub
issue or forum topic. Monoqueue treats it as such: a starred notification
becomes part of the item it is about. That leaves the messages that need an
actual reply. So when processing your inbox:

* If it needs a reply or some other action from you, star it and archive it.
* If it matters only after some date, use your mail program's snooze feature.
* Otherwise, archive it.

Your inbox can then reach zero even though your work has not. Since the source
reads only `INBOX` by default, add wherever your archived mail goes to its
`mailboxes`, or starred messages will leave the queue once archived.

## Deciding what matters

Rules turn priorities into scores. Consider these questions as a starting point:

* **Did I commit to it?** Bookmarked, starred, or assigned to you.
* **Is someone waiting on me personally?** A review request, or a mention.
* **How many people does it affect?** Reactions and comments are a rough guide.
* **Is it one of my main projects?** Favor a few repositories or tags.
* **How recently did something happen?** See below.

Here are some example rules for each of the first four questions:

```ini
[commitments]
bookmarked = bookmark                               -> +20: bookmarked
starred    = email/flagged                          -> +20: starred email
assigned   = "your-login" in issue/assignees/login  -> +5: assigned to me

[waiting-on-me]
review  = notification/reason == "review_requested" -> +15: my review requested
mention = notification/reason == "mention"          -> +10: mentions me

[reach]
reactions = (10 if issue/reactions/total_count > 10 else issue/reactions/total_count) -> +X: reactions
comments  = (5 if issue/comments > 20 else issue/comments / 4) -> +X: comments

[projects]
main-repo = "/your-org/your-repo/" in issue/url     -> +5: main project
main-tag  = "your-tag" in topic/tags                -> +5: main project's forum tag
```

Reactions and comments are capped, lest one popular issue bury everything else.
The README has a [longer example](../README.md#configuration), and each source's
section there lists what else its items offer to rules.

### Recent activity

Responding quickly is worth a lot: the other person is still paying attention,
and the details are fresh in both your minds. A quick answer now can save a long
exchange later. But if you score *only* by freshness, older items sink forever.

So give a large bonus to new activity that fades within days, and a small one
to items that have waited a very long time, if only to give them a decision:

```ini
[freshness]
fresh = (1728000 / (seconds_since_update + 43200) if seconds_since_update < 2592000 else 0) -> +X: fresh activity
stale = seconds_since_update > 31536000 -> +5: untouched for a year
```

The first rule adds 40 points at first, 20 after twelve hours, and about 3
after a week. If you have a backlog to clear, raise the second rule's value,
or if you are swamped with new requests, remove it.

### Tuning

Your first rules will be wrong. When an item near the top does not belong
there, look at the rules listed beside its score in `mq ui`, or run
`mq info <url>`, which also shows the data that rules can use. Then fix the
rule rather than skipping the item, so that you need not make the same decision
again. With the [agent plugin](agent.md) enabled, pressing `R` has an agent
propose the change.

Resist tuning for its own sake, though. The order need only be good enough that
the top item is worth doing.

## Working through the queue

Keep the queue up to date without having to think about it, e.g. with cron:

```
*/15 * * * * mq up tabs
5 * * * *    mq up
```

Then, when you have time for the queue, run `mq ui`. For each item:

1. **Open it** (`O`), and work out what the next action is.
   If that is not obvious, the [agent plugin](agent.md) can suggest one (`T`).

2. **Act.** If it takes a few minutes, do it now. If it is bigger,
   decide how long you will give it, and stop when that time is up.

3. **Reply** with the result, or with your progress,
   so that others know where things stand.

4. **Finish or defer it**, as described below. Then continue with the next.

### Finishing

There is no "done" button. An item is done when its source no longer reports
it: the issue is closed, the star removed, the tab closed. This way, there
is no second list to keep in step with where the work really happens.

Finished items remain on screen until you update the queue and restart `mq ui`.
To move them out of the way meanwhile, press `1` to defer them for a day.
GitHub results may be cached for a few hours, so closed issues can take awhile
to disappear.

An item with several sources stays until all of them let go of it:
closing an issue does not, for example, close your browser tab showing it.

### Deferring

When you have done your part and the ball is in someone else's court, defer the
item for 1 to 9 days with the number keys, or for longer with
`mq defer <url> <until>`. It returns when that time is up, *or* as soon as it is
updated, whichever comes first. So you need not guess how long an answer will
take: choose when you would want to follow up if none comes.

Reply first, then defer; otherwise, your own reply counts as an update,
and brings the item straight back.

### Promoting

Some items outgrow the tab or email they started as. Give such an item a GitHub
issue, so that the work can be seen and discussed by others, then run
`mq link <url> <issue-url>`. It remains a single item in your queue, now at the
issue's URL. With the [agent plugin](agent.md) enabled, pressing `I` does all of
this, drafting the issue for you to review.

## When there is too much

The queue will probably always hold more than you can do. That is expected: its
purpose is not to be emptied, but to make sure that the time you do have goes to
the right things. When you stop, whatever is left was less important, by your
own rules, than what you did.

If the same items keep coming back and you keep deferring them, consider saying
no: close the issue with an explanation, unassign yourself so that someone else
may take it, or delete the bookmark. A clear no is more useful to the person
waiting than silence.
