# J6P — lista zadań

## Zrobione (v1.0.0)

- [x] Konwersja obrazów RGB do indeksowanego PNG dla ANTIC D/E/F (`j6p prepare`).
- [x] Porównanie metod bezstratnych i wybór: predykcja kontekstowa + serie gamma.
- [x] Specyfikacja formatu J6P (`spec-2.0.0.md`).
- [x] Koder i dekoder referencyjny w Pythonie, jakość 1..100 (1 = bezstratnie).
- [x] Dekoder 6502 (MADS), zgodny bajt po bajcie z dekoderem w Pythonie.
- [x] Przeglądarka `.xex` dla D/E/F.
- [x] Usunięcie starej ścieżki DCT (J650).

## Do rozważenia

- [ ] Sprawdzić przeglądarkę na prawdziwym sprzęcie / w Altirze (czasy są z emulatora py65).
- [ ] Jakość 90..100 daje dziś ten sam wynik — rozszerzyć skalę o mocniejsze uproszczenia.
- [ ] Gdy obraz jest nieściśliwy (np. szum), zapisać go bez kompresji (dziś plik może być większy niż ekran).
- [ ] Przyspieszyć pętlę F (dziś ok. 120 cykli na piksel; najgorszy przypadek 5,3 s).
- [ ] Opcjonalne wyrównanie obrazów węższych niż ekran (dziś wyrównanie do lewej).
