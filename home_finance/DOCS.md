# Home Finance

Personal finances from bank extracts. Everything stays on your Home Assistant.

## Install

1. In Home Assistant, go to **Settings → Apps → App store**, open the menu and select **Repositories**.
2. Add `https://github.com/antoiba86/ha-financiapp`.
3. Open **Home Finance** and select **Install**. The first build takes a few minutes and needs internet access.
4. Start it and turn on **Show in sidebar**. It appears as **Finanzas** for administrators.

## Update

1. Select **Check for updates** in the App store menu, then update the app.
2. Compare the build id at the bottom of any page with the expected one. If it differs, Home Assistant is still running old files.

To print the expected build id, run this in the `home_finance` folder:

```shell
python3 -m app.version
```

## Import an extract

1. Add your account in **Más → Cuentas**.
2. Download the extract from your bank as Excel or CSV.
3. Open **Importar**, select the account and the file, then select **Revisar**. The app reads the file in the background, so you can leave the page. The file waits for you in **Pendientes**.
4. Check the page. If the dates or amounts look wrong, select **Cambia las columnas**.
5. Select **Importar**.

The app marks a row as repeated when the account already has it. If the row is a different transaction, open **Ya importados** and select it before you import.

To undo an import, open it in **Importar** and select **Deshacer esta importación**.

## Import from an automation

A program on your home network can send an extract to a webhook of Home Assistant. An automation then gives the file to the app.

The app finds the account from the columns of the file and from the transactions that you already have. It imports the file when the account is clear and no row has an error. In other cases the file waits for you in **Importar**.

The first file of each account needs you, because the app does not know its columns yet. A new kind of file needs you once too. BBVA has two kinds: the file of its website and the file of its phone app.

### Prepare Home Assistant

1. Think of a secret text of at least 20 characters. Write it in the **Configuration** tab of the app and restart the app.
2. Add the same text to `secrets.yaml` as `intake_token`.
3. Copy the `rest_command` of [finance.yaml](https://github.com/antoiba86/ha-financiapp/blob/main/packages/finance.yaml) to your `configuration.yaml`, then restart Home Assistant.
4. Create an automation, select **Edit in YAML** and paste the text below. Change `webhook_id` to another long secret text.

```yaml
alias: Finance extract intake
description: Give a bank extract from a webhook to Home Finance.
mode: queued
triggers:
  - trigger: webhook
    webhook_id: CHANGE-THIS-TO-A-LONG-SECRET-TEXT
    allowed_methods:
      - POST
    local_only: true
conditions:
  - condition: template
    value_template: >-
      {{ trigger.json is defined and trigger.json.filename is defined
         and trigger.json.content is defined }}
actions:
  - if:
      - condition: template
        value_template: "{{ trigger.json.content | length > 250000 }}"
    then:
      - action: persistent_notification.create
        data:
          title: Finanzas
          message: El archivo es demasiado grande. Súbelo en Importar.
    else:
      - action: rest_command.finance_intake_extract
        data:
          filename: "{{ trigger.json.filename }}"
          content: "{{ trigger.json.content }}"
        response_variable: answer
      - action: persistent_notification.create
        data:
          title: Finanzas
          message: >-
            {{ answer.content.message if answer.content is mapping
               else 'Finanzas ha respondido ' ~ answer.status }}
# Home Assistant keeps the data of each run. This keeps none, because the data is your extract.
trace:
  stored_traces: 0
```

To get the result on your phone, replace `persistent_notification.create` with the `notify` action of your phone.

### Send a file

Send a `POST` request to `http://YOUR-HOME-ASSISTANT:8123/api/webhook/YOUR-WEBHOOK-ID` with this JSON. The file is in base64.

```json
{"filename": "extracto.xlsx", "content": "UEsDBBQ..."}
```

From a computer, write the name of the file and run:

```shell
FILE=extracto.xlsx
printf '{"filename": "%s", "content": "%s"}' "$FILE" "$(base64 < "$FILE" | tr -d '\n')" |
  curl -H "Content-Type: application/json" --data-binary @- "http://YOUR-HOME-ASSISTANT:8123/api/webhook/YOUR-WEBHOOK-ID"
```

The largest file for an automation is 180 KB. Upload a larger file in **Importar**. The webhook accepts only your home network, and a Tailscale address is not part of it.

Anyone on your home network who knows the address of the webhook can send a file. They cannot see your data, and you can undo each import.

## See your month

**Inicio** starts with the total of your accounts. If the balance of an account is missing, the page names it and the total does not include it.

Below the total, four figures show the current month, or the last month with transactions. Use the arrows to change the month, or the buttons for several months or a year. To see other months, open **Elegir meses**, select the first and the last month, then select **Ver**.

The line in a figure shows up to 6 complete months. The current month is not in the line, because it is not complete.

In the current month, the app compares the days until your last imported transaction with the same days of the previous month.

### Start the month on payday

1. Go to **Más → Ajustes**.
2. Select the first day when your salary can arrive, then select **Guardar**.

With day 27, February goes from 27 January to 26 February. This changes every month in the app. To go back, select day 1.

## Set a budget

1. Go to **Más → Presupuestos**.
2. Write how much you want to spend each month in a category. Leave a category empty if you do not want a budget for it.
3. Select **Guardar**.

Below each category, the page shows your average of the last 3 complete months. It is too low if an extract of those months is missing.

**Inicio** shows the most used budget first. The total is only for the categories with a budget. Because a refund makes the spending smaller, it also gives money back to the budget.

The budget is the same for every month. If you change it, the earlier months use the new amount too.

## See your balances

**Inicio** shows the balance of each account. Select an account to see its chart and the balance at the end of each month. Touch the chart to see the balance of a day.

Some banks, such as Trade Republic, do not give the balance in the extract. The app then adds up all the transactions of the account, starting from zero. This is correct when you import every transaction since you opened the account.

If the balance is different from the one in your bank, or if the app cannot calculate it, an earlier extract is missing. Import that extract, or open the account, write the balance and the day, then select **Guardar**. The app calculates the other days from your transactions.

## See your transactions

1. Open **Movimientos**, or select an account in **Inicio** and then **Ver movimientos**.
2. To search, write a shop, a product, a text of the bank or an amount such as `45,30`, then select **Buscar**.
3. To filter, select the dates, a category or an account. To see everything again, select **Quitar los filtros**.
4. To save the list, select **Descargar en CSV**.

The totals are for what you select. A transfer counts as spending when it goes out and as income when it comes in. Withdrawn cash counts as spending when you withdraw it. A refund makes the spending smaller.

### Write what you bought

The bank gives the shop and not the product. To add it, open the transaction, write it in **Producto** and select **Guardar el producto**. This is for that transaction only.

**Movimientos** shows the product below the shop. The search and the CSV include it. To remove a product, save the field empty.

### Choose what counts

Open a transaction and select **No contar** to leave it out of your spending and income. To count it again, open it and select **Contar como gasto** or **Contar como ingreso**. To do this for every transaction with the same name, change the category to **No cuenta** and leave **Usarla siempre** selected.

Buying shares or funds counts as spending in **Inversiones**, and selling them counts as income.

## See your recurring charges

**Más → Recurrentes** shows the charges that repeat every 1, 2, 3, 6 or 12 months. The app needs 3 charges with the same frequency, or 2 for a bill that comes once or twice a year. The dates and amounts of the next charges are an estimate from the last ones.

When a bill such as electricity changes each time, the page uses the average of the last year. When the price of a subscription goes up, you see a warning for 45 days.

If a charge is missing or does not repeat, open one of its transactions and change **Se repite**. This is for all the transactions of that merchant. It does not change your totals.

To see only these transactions, select **Solo recurrentes** in **Movimientos**.

## Add your tickets

A computer on your home network with [Ollama](https://ollama.com) reads the tickets. Nothing leaves your home.

1. On that computer, let Ollama accept connections from your network and download a model that reads images: `ollama pull qwen3-vl:8b-instruct`.
2. In Home Assistant, open the options of the app and write the address in **Ollama address**, with its port. Use the IP address of the computer: `http://IP_ADDRESS:11434`. To use another model, write its name in **Model for tickets**.
3. Restart the app.
4. Open **Más → Tickets**, take a photo or select your files, then select **Añadir**.

Photograph one ticket at a time, flat and complete. Remove other tickets from behind it, because the model can read their prices.

The model can make mistakes, so the app checks each ticket:

- The shop and the total are there.
- The date is in the last year.
- The products add up to the total.

If one of these is wrong, the ticket waits in **Por revisar**. Open it to correct the data, then select **Guardar el ticket**. For a photo on its side, **Girar y leer** turns it and reads it again.

If you paid a part with points, **Pagado con tarjeta** is the amount of the bank charge. Tickets do not change your totals.

If Ollama is off, the tickets wait in **En cola**. The app tries again after 1 minute, and later every 30 minutes at most.

### The bank charge of a ticket

The app looks for the charge of each saved ticket. It looks again after each import, because the ticket can arrive before the charge or after it.

- **The amount, the date and the shop agree:** the app links them. The charge can be from 1 day before the ticket to 5 days after it.
- **The shop has another name in the bank, more than one charge fits, or the charge is 6 to 15 days later:** the ticket waits in **Por unir a su cargo**. Open it and select **Es este**. The app remembers the name for the next ticket of that shop.
- **There is no charge yet:** the ticket is in **Pendientes del banco**. **Inicio** shows the total on its own line, outside your spending.
- **The charge does not arrive in 15 days:** the app tells you. Open the ticket, then choose another transaction or select **No tendrá cargo**.

Only the charge counts in your totals, never the ticket. Cash has no charge, because the withdrawal already counted.

If a link is wrong, open the ticket and select **No es este cargo**.

### Send a ticket from an automation

Home Assistant can add a ticket while the app is closed.

1. Follow [Prepare Home Assistant](#prepare-home-assistant), because the token is the same. Copy both parts of the `rest_command`.
2. Use `rest_command.finance_intake_ticket` in your own automation. Its variable `ticket` holds the data.

Without an automation of your own, create one with this text. Change `webhook_id`.

```yaml
alias: Finance ticket intake
description: Give a ticket from a webhook to Home Finance.
mode: queued
triggers:
  - trigger: webhook
    webhook_id: CHANGE-THIS-TO-ANOTHER-LONG-SECRET-TEXT
    allowed_methods:
      - POST
    local_only: true
conditions:
  - condition: template
    value_template: "{{ trigger.json is mapping }}"
actions:
  - if:
      - condition: template
        value_template: "{{ trigger.json | to_json | length > 250000 }}"
    then:
      - action: persistent_notification.create
        data:
          title: Finanzas
          message: El ticket es demasiado grande. Súbelo en Tickets.
    else:
      - action: rest_command.finance_intake_ticket
        data:
          ticket: "{{ trigger.json }}"
        response_variable: answer
      - action: persistent_notification.create
        data:
          title: Finanzas
          message: >-
            {{ answer.content.message if answer.content is mapping
               else 'Finanzas ha respondido ' ~ answer.status }}
trace:
  stored_traces: 0
```

To send a photo or a PDF, send its base64 text. Ollama reads it as if you had uploaded it. The largest file is 180 KB.

```json
{"content": "/9j/4AAQ..."}
```

To send the data, use these fields. Nothing reads the ticket, but the app checks it in the same way.

```json
{
  "merchant": "Supermercado Falso",
  "date": "2031-03-15",
  "time": "18:05",
  "total": "4,35",
  "card_amount": "4,35",
  "payment_method": "card",
  "items": [
    {"name": "Pan", "total": "3,00", "quantity": "2", "unit": "ud", "unit_price": "1,50"},
    {"name": "Tomates", "total": "1,35"}
  ]
}
```

- Write an amount as a text or as a number. For a discount, add a product with a negative amount.
- `payment_method` is `card`, `cash` or `other`. `unit` is `ud`, `kg` or `l`.
- Every field is optional. If the ticket has no shop, date, total or products, it waits in **Por revisar**.
- Add `content` to keep the photo with the data.
- Send the time when you know it. The app takes two equal messages as the same ticket.

The answer has a `status`, a `message` in Spanish and the number of the `ticket`. The status is `saved`, `needs_review`, `reading`, `waiting`, `repeated` or `failed`.

If the app cannot read a value, it leaves the value empty and the ticket waits in **Por revisar**. If the name of a field is unknown, the app stores nothing and the message names the field.

## Show your totals in Home Assistant

The app can give your totals to Home Assistant as sensors. You can use them in a dashboard or in an automation.

1. Install the **Mosquitto broker** app and add the MQTT integration, if you do not have them.
2. In the options of Home Finance, turn on **Sensors** and save.
3. Restart the app. **Más → Diagnóstico** shows **Conectados**.

You do not write a password. Home Assistant gives the app the connection to the Mosquitto app. The app cannot use another broker.

| Sensor | Value |
|---|---|
| `sensor.home_finance_spending` | The spending of this month |
| `sensor.home_finance_category_...` | The spending of this month in each category |
| `sensor.home_finance_budget_left` | What is left of all your budgets |
| `sensor.home_finance_last_week` | The spending of the last complete week, from Monday to Sunday |
| `sensor.home_finance_to_review` | The tickets that need you |

- The sensors have totals only. They never have a shop or a single transaction.
- Every user of Home Assistant and every program that reads your broker can see these totals.
- Home Assistant keeps the history of the sensors.
- A category that you rename keeps its sensor. The sensor of a deleted category goes away.
- To remove the sensors, turn off **Sensors** and restart the app.

### Get a weekly summary on Telegram

You need the sensors and a Telegram bot in Home Assistant. Create an automation with this text. Change `chat_id` to your own chat.

```yaml
alias: Finance weekly summary
description: Send the spending of the last week on Telegram.
mode: single
triggers:
  - trigger: time
    at: "09:00:00"
    weekday: mon
conditions:
  - condition: template
    value_template: "{{ has_value('sensor.home_finance_last_week') }}"
actions:
  - action: telegram_bot.send_message
    data:
      chat_id: 123456789
      title: Finanzas
      message: "{{ state_attr('sensor.home_finance_last_week', 'message') }}"
      parse_mode: plain_text
```

If you have more than one bot, add its `config_entry_id`. The message is similar to this one:

```text
Semana del 3 al 9 de marzo
Gastos: 90,00 € (85,00 € más que la semana anterior)
Gastos del mes: 93,07 €
Presupuesto libre: 206,93 €
Por revisar: 1 ticket
```

If your last extract ends before Sunday, the message says so, because the total is not complete.

## Categories and rules

To change a category, open the transaction, select the category and select **Guardar**. To use it for every transaction of that shop, leave **Usarla siempre** selected. This adds a rule.

To change a name, open the transaction, write the name and select **Guardar el nombre**. To use it for every transaction with that bank name, also the future ones, leave **Usarlo siempre** selected, which adds a rule. You can always see the original text of the bank below.

If the bank does not name the company or the person, the new name is only for that transaction. For the future ones, add a rule with some words of the bank text.

To change several transactions, select **Cambiar varios** below the list in **Movimientos**. Mark the transactions, then select a category, write a name or do both. This does not add a rule.

To add a rule for some words of the bank text, go to **Más → Reglas**. A rule can give a name, a category or both. The newest rule wins. A rule never changes what you changed by hand.

When the same amount leaves one account and enters another within 5 days, **Movimientos** shows a possible transfer. Until you answer, it counts as spending in one account and as income in the other. If both accounts are yours, answer **Sí** to leave the pair out of your totals.

## Data and backups

Everything is stored in the app's `/data` folder and included in Home Assistant backups. The app stops briefly while a backup is made. Uninstalling the app can delete its data, so make a backup first.
