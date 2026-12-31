# Commands that work without AI

Radheya understands these commands by itself: no API key, no AI model and no waiting. Type them, or say them.

- **Capital letters don't matter,** and polite words are fine: "please take a screenshot" works too.
- **With an AI model connected,** you can use your own words. These commands stay instant in the default `hybrid` mode. The ones marked **\*** go to the AI first, because it understands them better.
- **Some need the internet,** such as weather, news and currencies. They still need no API key.
- **Some need the desktop app** (marked 🖥). The web version can't control your PC.
- **Words like `pasta` or `Pune` are examples.** Use your own.

`tests/test_docs.py` checks every command on this page, so the list stays correct.

## Reminders and timers

| Say or type | What it does | Tool |
|---|---|---|
| `remind me to call mom at 6 pm` · `remind me to drink water every 2 hours` | Sets a reminder, also a repeating one | `set_reminder` |
| `wake me up at 7` · `set an alarm for 6:30 am` | Sets an alarm | `set_reminder` |
| `set a timer for 10 minutes` · `5 minute timer for pasta` | Starts a timer | `set_timer` |
| `show my reminders` · `how much time is left` | Lists reminders and timers | `list_reminders` |
| `snooze` · `snooze for 15 minutes` · `snooze for 2 hours` | Repeats the last reminder later (10 minutes if you don't say) | `snooze_reminder` |
| `move my dentist reminder to 5 pm` · `change reminder 3 to tomorrow at 9` | Moves a reminder | `change_reminder` |
| `cancel reminder 3` · `cancel the timer` · `cancel all reminders` | Cancels them | `cancel_reminder` |

Times can be written in many ways: `in 10 minutes`, `half past 6`, `tomorrow at 9`, `on friday at 10am`,
`on 25 december`, `every weekday at 7`, `every monday and thursday at 6 pm`.

## Notes, to-dos and memory

| Say or type | What it does | Tool |
|---|---|---|
| `take a note buy a new charger` · `note that the wifi code changed` | Saves a note | `add_note` |
| `show my notes` · `find charger in my notes` | Shows or searches your notes | `list_notes` |
| `delete note 2` | Deletes a note | `delete_note` |
| `add buy milk to my to-do list` | Adds a task | `add_todo` |
| `show my to-do list` | Shows open tasks | `list_todos` |
| `mark buy milk as done` · `complete task 2` | Finishes a task | `complete_todo` |
| `delete buy milk from my to-do list` · `delete task 2` | Deletes a task | `delete_todo` |
| `remember that my exam is on 20 March` **\*** | Remembers a fact about you | `remember` |
| `what do you remember about me` | Shows what it remembers | `recall_memories` |
| `forget my exam` | Deletes matching facts | `forget` |

## Maths, units and money

| Say or type | What it does | Tool |
|---|---|---|
| `what is 15% of 2400` · `25 * 4` · `square root of 144` · `sqrt 16` · `5!` · `10 mod 3` | Calculates | `calculate` |
| `10 miles to km` · `-40 c to f` · `how many minutes in 2 hours` | Converts units | `convert_units` |
| `100 dollars to rupees` · `100€ to inr` | Converts money at today's rate | `convert_currency` |
| `flip a coin` | Heads or tails | `flip_coin` |
| `roll a dice` · `roll 2 dice` | Rolls 1 to 10 dice | `roll_dice` |
| `random number` · `pick a number between 1 and 10` | Picks a random integer (default 1-100) | `random_number` |

Units: length, weight, volume, area, speed, time, data size and temperature.

## Information

| Say or type | What it does | Tool |
|---|---|---|
| `what time is it` · `today's date` | Time and date | `current_datetime` |
| `what time is it in London` | Time in another city | `world_time` |
| `weather in Pune` · `weather in Pune tomorrow` · `will it rain` | Weather now, or a forecast | `weather` |
| `news` · `news about cricket` | Headlines | `news` |
| `define serendipity` · `what does serendipity mean` | Dictionary | `define_word` |
| `wikipedia albert einstein` | Short summary | `wikipedia` |
| `search for python tutorials` · `search lofi on youtube` | Opens a web search | `web_search` |

Say `set my city to Pune` once, and plain `weather` uses it.

## E-mail and contacts

| Say or type | What it does | Tool |
|---|---|---|
| `check my email` | Lists unread e-mails | `check_email` |
| `read email 2` | Reads one of them | `read_email` |
| `send an email to Ritesh saying the demo moved to Friday` **\*** | Shows the e-mail, and sends it after your yes | `send_email` |
| `add contact Ritesh with email ritesh@example.com` | Saves a contact | `add_contact` |
| `show my contacts` | Lists them | `list_contacts` |
| `whatsapp to Ritesh saying I am on my way` **\*** | Opens WhatsApp with the message ready | `whatsapp_message` |

## Music

| Say or type | What it does | Tool |
|---|---|---|
| `play Kesariya on youtube` | Plays the first video found | `youtube_play` |
| `play music` · `play songs by Arijit Singh` 🖥 | Plays files from your music folder | `play_music` |
| `pause the music` · `next song` · `stop the music` 🖥 | Controls the player | `music_control` |

## Your PC 🖥

| Say or type | What it does | Tool |
|---|---|---|
| `open notepad` · `open downloads` · `open github` | Opens apps, folders and websites | `open_app` |
| `close chrome` | Closes an app | `close_app` |
| `volume 40` · `volume up` · `mute` | Sound | `volume` |
| `brightness 60` · `full brightness` | Screen brightness | `brightness` |
| `take a screenshot` | Saves the screen as a picture | `take_screenshot` |
| `type hello world` | Types into the active window | `type_text` |
| `press ctrl c` · `show desktop` | Presses keys | `press_keys` |
| `what's on my clipboard` · `copy hello to clipboard` | Clipboard | `clipboard` |
| `lock the computer` · `shutdown in 5 minutes` · `cancel shutdown` | Power, asks first when needed | `power` |
| `system status` | Processor, memory and disk | `system_status` |
| `battery` | Battery level | `battery_status` |
| `am i online` | Network | `network_info` |
| `find my resume pdf` | Finds files | `find_files` |
| `open 1` | Opens a file from the last list | `open_file` |
| `recent downloads` | Newest downloads | `recent_files` |
| `create a folder called Trip on the desktop` | Creates a folder | `create_folder` |

## The assistant itself

| Say or type | What it does | Tool |
|---|---|---|
| `what can you do` | Shows help | `assistant_help` |
| `switch to gemini` · `use claude` | Changes the AI model | `switch_model` |
| `list models` · `which model are you using` | Shows the AI models | `list_models` |
| `ask gemini why is the sky blue` | Asks one model once | `ask_model` |
| `compare models: explain recursion` | Asks every model | `compare_models` |
| `new chat` | Starts a new conversation | `new_conversation` |
| `speak faster` · `use a male voice` · `mute voice` | Changes the voice | `adjust_speech` |
| `read my clipboard` | Reads it aloud (desktop app) | `read_aloud` |
| `dark mode` · `call me Owskar` · `set wake word to radheya` | Changes a setting | `change_setting` |
| `show settings` | Lists the settings | `show_settings` |

Say **stop** at any time to interrupt.

## Is a command missing?

Try it with an AI model, which understands many more. If it should work without AI too,
[open an issue](https://github.com/Owskar/Radheya/issues/new/choose) with the exact sentence.
To add it yourself, see [How Radheya works](how-it-works.md#add-an-offline-command).
