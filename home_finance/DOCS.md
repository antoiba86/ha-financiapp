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

## See your transactions

1. Open **Movimientos**, or select an account in **Inicio**.
2. Select an account and a month, then select **Ver**.

The totals are for the account and the month that you select. If you see all the accounts together, money that you move between them counts as money out and as money in.

## Data and backups

Everything is stored in the app's `/data` folder and included in Home Assistant backups. The app stops briefly while a backup is made. Uninstalling the app can delete its data, so make a backup first.
