# Reef Factory für Home Assistant (inoffiziell)

Zeigt Geräte von Reef Factory in Home Assistant an. **Nur lesen**, es wird nichts am Gerät gesteuert oder verändert. Inoffiziell und nicht mit Reef Factory verbunden.

| Gerät | Anbindung | Werte |
|---|---|---|
| Reef Flare (Lampe) | lokal per IP-Adresse | Gehäusetemperatur, Modus, Programm, Intensität, 7 Kanäle (berechnet) |
| Dosing Pump ATO | Vermittler in Home Assistant | heute nachgefüllt (mL), Restmenge/Füllstand laut Zähler, letzte Nachfüllung, Verbindung |

## Installation (HACS / Marketplace)
1. Einstellungen → Marketplace (bzw. HACS) → Menü → **Benutzerdefiniertes Repository / Add from link**.
2. `https://github.com/SyfKoJin/saltcircuit-ha-reef-factory`, Typ **Integration**.
3. Installieren, Home Assistant neu starten.
4. Einstellungen → Geräte & Dienste → Integration hinzufügen → **Reef Factory**.

## Reef Flare
Beim Hinzufügen gibt es kein Feld für eine IP-Adresse: Die Integration durchsucht dein Heimnetz (das /24-Netz von Home Assistant) nach Geräten, die wie eine Reef Flare antworten, und zeigt die Treffer zur Auswahl an (schon eingerichtete Lampen werden ausgelassen). Findet sie nichts, kannst du die Suche wiederholen oder (nur dann) die Adresse der Lampe selbst eintragen; die Adresse wird geprüft, es muss eine Reef Flare antworten. Gerätename vorgegeben als `Aquarium_Reef_Flare`, änderbar.

**Zuordnung über die Seriennummer:** Die Lampe wird an ihrer Seriennummer erkannt. Die IP-Adresse gilt nur, solange das Gerät dort antwortet: Fällt die Verbindung aus, sucht die Integration die Lampe im Netz (höchstens alle 10 Minuten) und übernimmt die neue Adresse automatisch.

**Automatisch entdeckt:** Sobald die Integration einmal eingerichtet ist (Lampe oder ATO), sucht sie beim Start und danach stündlich nach neuen Lampen im Netz. Gefundene erscheinen in Geräte & Dienste oben unter „Entdeckt“ und müssen nur noch bestätigt werden.

## Dosing Pump ATO
Die ATO verbindet sich mit `api.reeffactory.com:444` (TLS ohne strenge Zertifikatsprüfung). Damit Home Assistant mitlesen kann:
1. Im DNS (z. B. AdGuard Home oder Router) `api.reeffactory.com` auf die IP deines Home Assistant umleiten.
2. Integration hinzufügen und „Dosing Pump ATO“ wählen. Home Assistant wartet bis zu zwei Minuten, bis sich eine ATO meldet (nach dem Einschalten oder kurzem Stromtrennen), und zeigt ihre Seriennummer (beginnt mit `RFDA`) zur Bestätigung an. Meldet sich keine, kannst du erneut warten oder (nur dann) die Seriennummer selbst eintragen.
3. Der Vermittler leitet alle Daten unverändert an die echte Cloud weiter (Adresse über öffentliches DNS 1.1.1.1), die App funktioniert weiter.

Die Ports 442 und 444 müssen auf dem Home-Assistant-Host frei sein. Das Zertifikat wird selbst erzeugt und liegt im Konfigurationsordner unter `reef_factory/`.

Hinweis: Der Wert „Restmenge/Füllstand laut Zähler“ ist die Rechnung des Geräts, kein gemessener Wasserstand.

## Tests
`python -m unittest discover -s tests` für das Protokoll, `PYTHONPATH=. pytest` für die Home-Assistant-Tests (`pytest-homeassistant-custom-component`).

Lizenz: MIT. Protokollwissen zur Lampe teils aus dem Projekt reef-factory-local (MIT), siehe `THIRD_PARTY_LICENSE_reef-factory-local`.

## Releases
Beim Push auf `main` legt eine GitHub Action automatisch das Release `v<Version>` an, wenn es diese Version noch nicht gibt. Die Version steht in `custom_components/reef_factory/manifest.json`, die Beschreibung kommt aus dem passenden Abschnitt in `CHANGELOG.md`. Für eine neue Version also beide Dateien anpassen.

## Protokoll
Bei Problemen auf der Integrationsseite „Debug-Protokollierung aktivieren“ wählen, Fehler nachstellen und wieder deaktivieren; Home Assistant lädt dann das Protokoll als Datei herunter. Dauerhaft: in der `configuration.yaml` unter `logger:` `custom_components.reef_factory: debug` setzen. Im Protokoll stehen nur Seriennummern, Adressen und Meldungstypen, nie Zugangsdaten oder WLAN-Daten.
