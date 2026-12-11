# Änderungen

## 0.11.0
- Dosing Pump ATO: Neuer Schalter „Cloud-Weiterleitung“ (normal an). Aus: Home Assistant gibt nichts an die Reef-Factory-Cloud weiter und beantwortet die ATO nur selbst (Notbetrieb); die App sieht die ATO dann nicht, Home Assistant steuert sie weiter. Beim Umschalten verbindet sich die ATO neu. Die Einstellung bleibt nach einem Neustart erhalten. Zum Testen des Notbetriebs ohne den Internetzugang zu sperren.

## 0.10.2
- Dosing Pump ATO bei Internetausfall: Der Notbetrieb greift jetzt schnell genug. Bisher wartete Home Assistant je Cloud-Adresse bis zu 10 s, bevor es das Gerät selbst beantwortete; die ATO gab vorher auf und baute die Verbindung im 25-Sekunden-Takt immer neu auf (Verbindung wechselte ständig zwischen an und aus). Jetzt darf der Verbindungsaufbau zur Cloud (Namensauflösung eingeschlossen) insgesamt 4 s dauern, und nach einem Fehlschlag wird die Cloud 60 s lang nicht versucht.

## 0.10.1
- Dosing Pump ATO: Befehle (z. B. Pumpe einschalten) gehen jetzt auch, wenn die Cloud noch keine Sitzungskennung geschickt hat (typisch nach einem Neustart von Home Assistant, solange die App die ATO nicht abgefragt hat). Home Assistant meldet sich dann selbst bei der ATO an (`daConnect/join` mit eigener Kennung) und schickt den Befehl mit dieser Kennung. Vorher kam „keine Verbindung zum Gerät“, obwohl der Sensor „Verbindung“ grün war.

## 0.10.0
- Dosing Pump ATO: Schalter „Pumpe“ schaltet wie „Turn on“ und „Ausschalten“ der App (Einschalten holt die vorherige Betriebsart zurück, Ausschalten gilt dauerhaft). Neu: Eingabe „Pausendauer“ (Minuten) und Knopf „Pause starten“: die Pumpe ist so lange aus und schaltet sich selbst wieder ein. Der Schalter trägt bei Aus die Attribute `aus_seit`, `pause_minuten` und `pause_ende` (die ATO meldet die Restzeit nicht, Home Assistant rechnet sie).

## 0.9.3
- Korrektur zu 0.9.2: Die Statusabfrage nach einer Handdosierung kommt wieder 1 Sekunde nach dem Befehl. Die verzögerte Abfrage änderte nichts an der gemeldeten Menge, die ATO zählt sie selbst (sie hängt von der Kalibrierung ab).

## 0.9.2
- Neu: Binärsensor „Wasserstand hoch“ (die App meldet „Hoher Wasserstand entdeckt. Beide Level-Sensoren sind unter dem Wasserstand“). Bestätigt: Wasserstand 1 = über dem oberen Sensor.
- Neu: Ereignis „Meldung“ für ATO-Meldungen, die die Integration noch nicht kennt (z. B. „Maximale Nachfüllzeit überschritten“). Es trägt `topic`, `subtopic` und `data` der Rohmeldung (Zugangs- und WLAN-Daten werden nie weitergegeben) und schreibt eine Warnung ins Log. So wird erkennbar, wie die ATO solche Warnungen sendet.
- Die letzten Werte der ATO bleiben nach einem Neustart von Home Assistant erhalten und stehen sofort wieder da (die ATO meldet sich sonst oft erst, wenn die App sie abfragt). Befehle gehen weiterhin erst, wenn die ATO verbunden ist.
- Handdosierung: Die Statusabfrage kam erst nach der gemeldeten Menge (in 0.9.3 zurückgenommen).

## 0.9.1
- Fehler behoben: Schickt die ATO nur einen Teil des Status (z. B. nach dem Genauigkeitstest), blieb das Kalibrierdatum nicht erhalten und „Kalibrierung fällig“ sprang fälschlich an.
- Neu: Auswahl „Kalibrier-Erinnerung“ (1 Woche, 2 Wochen, 1 Monat, 3 Monate) und Sensor „Kalibrierstatus“ (bereit, Genauigkeitstest läuft / abgeschlossen).
- Der Mini-DNS liest `/etc/resolv.conf` nicht mehr im Event-Loop (Warnung von Home Assistant).

## 0.9.0
- Dosing Pump ATO jetzt steuerbar: Schalter „LED-Hintergrundbeleuchtung“, Auswahl „Betriebsart“ (Automatik / Bis oberer Sensor) und „Wartezeit Automatik“ (Sofort, 10, 30, 60 Minuten), Eingabe „Dosiermenge manuell“ plus Knopf „Manuell dosieren“. Befehle gehen nur, wenn die ATO verbunden ist; sie werden zwischen zwei Cloud-Nachrichten eingefügt, mit der Sitzungskennung der Cloud.
- Neue Sensoren: „Wasserstand“ als Text (unter / ok / über, ersetzt „Wasserstandsmeldung“), „Tage bis Kalibrierung“, „Kalibrierdatum“, „Kalibrierfaktor“ und die Warnung „Kalibrierung fällig“.
- Der Vermittler liest dazu mehr Felder aus dem Status (Betriebsart, Wartezeit, LED, Kalibrierung).

## 0.8.0
- Lernmodus für die Dosing Pump ATO (nur im Debug-Log): Das Protokoll zeigt jetzt auch die Befehle der Cloud/App an die ATO (z. B. manuelles Dosieren, Kalibrieren, LED, Ausschalten) und den kompletten Status der ATO. Zugangs-, WLAN- und Anmeldedaten werden geschwärzt oder gar nicht ausgegeben. Ohne Debug-Log ändert sich nichts.

## 0.7.0
- Dosing Pump ATO: Notbetrieb ohne Cloud. Ist die Reef-Factory-Cloud nicht erreichbar, beantwortet Home Assistant die Anmeldung der ATO selbst und fragt den Status ab; alle 2 Minuten wird geprüft, ob die Cloud zurück ist.
- Schutz: Die Seriennummer eines aktiven Geräts wird keiner anderen Adresse gegeben; Verbindungen ohne Meldung für 2 Minuten werden beendet.
- Neu: Ereignis „Nachfüllung“ und Binärsensor „Behälter fast leer“ (standardmäßig deaktiviert).

## 0.6.1
- Mini-DNS: Fragen werden zuerst an den Router weitergereicht (Standard-Gateway), danach an die DNS-Server des Hosts; das interne Netz von Home Assistant und die eigene Adresse werden ausgelassen, damit keine Schleife entsteht, wenn der Router Home Assistant als DNS-Server verteilt.

## 0.6.0
- Dosing Pump ATO: Eingebauter Mini-DNS-Server (Port 53), der nur `api.reeffactory.com` auf Home Assistant umleitet und alles andere weiterreicht. Ist Port 53 belegt (z. B. AdGuard-Add-on), gibt es eine Reparaturmeldung mit der Anleitung für die DNS-Umschreibung.
- Während der ATO-Suche läuft der Mini-DNS ebenfalls.

## 0.5.2
- Mehr Protokollmeldungen (Debug): Suche nach Lampen, Adresswechsel, Verbindungen und Meldungstypen der ATO (nie Inhalte oder Zugangsdaten). Der Schalter „Debug-Protokollierung aktivieren“ auf der Integrationsseite greift jetzt sicher (`loggers` im Manifest).

## 0.5.1
- Salt-Circuit-Icon für die Integration (ab Home Assistant 2026.3 sichtbar in Geräte & Dienste und HACS).

## 0.5.0
- Reef Flare wird über die Seriennummer zugeordnet; die IP-Adresse wird nur als zuletzt bekannter Wert gespeichert und automatisch nachgeführt, wenn die Lampe unter einer neuen Adresse antwortet.
- Reef Flare hinzufügen: kein Feld für die IP-Adresse mehr, es werden nur im Heimnetz gefundene Lampen zur Auswahl angezeigt.
- Reef Flare: Nur wenn die Suche nichts findet, gibt es zusätzlich die Möglichkeit, die Adresse selbst einzutragen (wird geprüft).
- Dosing Pump ATO: Beim Hinzufügen beobachtet Home Assistant den Datenverkehr und bietet die Seriennummer des sich meldenden Geräts an; manuelle Eingabe nur, wenn nichts gemeldet wurde.
- Neue Lampen im Heimnetz werden im Hintergrund gefunden (beim Start und stündlich) und unter „Entdeckt“ angeboten.

## 0.4.0
- Reef Flare: Beim Hinzufügen kann die IP-Adresse leer bleiben, dann wird das Heimnetz nach der Lampe durchsucht (Konfigurationsabfrage auf Port 80, Seriennummer muss zu einer Reef Flare gehören).

## 0.3.0
- Neue gemeinsame Integration `reef_factory` (ersetzt `reef_factory_ha`): Reef Flare und Dosing Pump ATO in einer Integration, Auswahl beim Hinzufügen.
- Neu: Dosing Pump ATO (nur lesen). Das Gerät meldet sich bei einem Vermittler in Home Assistant, der alles unverändert an die Reef-Factory-Cloud weiterleitet. Die App bleibt nutzbar.
- Reef Flare: Entity-IDs unverändert (bei Gerätename `Aquarium_Reef_Flare`).
