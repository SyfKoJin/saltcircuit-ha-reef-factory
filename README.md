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
IP-Adresse der Lampe eintragen (am besten im Router fest vergeben). Gerätename vorgegeben als `Aquarium_Reef_Flare`, änderbar.

## Dosing Pump ATO
Die ATO verbindet sich mit `api.reeffactory.com:444` (TLS ohne strenge Zertifikatsprüfung). Damit Home Assistant mitlesen kann:
1. Im DNS (z. B. AdGuard Home oder Router) `api.reeffactory.com` auf die IP deines Home Assistant umleiten.
2. Integration hinzufügen und die Seriennummer (beginnt mit `RFDA`) eintragen.
3. Der Vermittler leitet alle Daten unverändert an die echte Cloud weiter (Adresse über öffentliches DNS 1.1.1.1), die App funktioniert weiter.

Die Ports 442 und 444 müssen auf dem Home-Assistant-Host frei sein. Das Zertifikat wird selbst erzeugt und liegt im Konfigurationsordner unter `reef_factory/`.

Hinweis: Der Wert „Restmenge/Füllstand laut Zähler“ ist die Rechnung des Geräts, kein gemessener Wasserstand.

## Tests
`python -m unittest discover -s tests` für das Protokoll, `PYTHONPATH=. pytest` für die Home-Assistant-Tests (`pytest-homeassistant-custom-component`).

Lizenz: MIT. Protokollwissen zur Lampe teils aus dem Projekt reef-factory-local (MIT), siehe `THIRD_PARTY_LICENSE_reef-factory-local`.
