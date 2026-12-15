# Katalog Addonów MotionBlender (84 narzędzia)

Pełna lista wszystkich narzędzi dostępnych w `mobu_tools_manager` do wygodnego wyboru przy budowaniu paczek `.zip`.

## Szybkie budowanie paczki

- **Wizualny wybór (okienko z checkboxami i wyszukiwarką):**
  ```powershell
  py build_bundle.py --gui
  ```
- **Z gotowego presetu ([bundle_presets.json](file:///w:/Repo/MotionBlender/config/Scripts/bundle_presets.json)):**
  ```powershell
  py build_bundle.py --preset foot_grounding_pack
  ```
- **Własna lista wybranych ID z tabel poniżej:**
  ```powershell
  py build_bundle.py --name MojZestaw --features viewer.foot_pin fcurves.contact_lock viewer.rotation_motion_path
  ```

> [!TIP]
> Każda wygenerowana paczka domyślnie dodaje dynamiczne menu górne **Motion Blender** wyłącznie ze spakowanymi narzędziami oraz tryb `hotkeys_mode = safe`, dzięki czemu **nie nadpisuje** cudzych skrótów ani `ActionScript.txt`.

---

## Gotowe presety ([bundle_presets.json](file:///w:/Repo/MotionBlender/config/Scripts/bundle_presets.json))

| Preset (`--preset`) | Zawarte addony |
| --- | --- |
| `motion_path_suite` | `viewer.motion_path_smooth_brush`, `viewer.motion_path_grab_brush`, `viewer.motion_path_time_offset`, `viewer.rotation_motion_path`, `viewer.foot_pin` |
| `fcurves_cleanup_pack` | `fcurves.smooth_brush`, `fcurves.grab_brush`, `fcurves.smooth_keys`, `fcurves.flatten_keys`, `fcurves.warp_curve`, `fcurves.feather_neighbors`, `fcurves.contact_lock`, `fcurves.knee_pop_soften`, `fcurves.limb_pop_sculpt`, `fcurves.sync_loop_tangents` |
| `foot_grounding_pack` | `viewer.foot_pin`, `fcurves.contact_lock`, `fcurves.knee_pop_soften`, `fcurves.limb_pop_sculpt` |
| `dynamic_parenting_pack` | `objects.parent_child_constraint`, `objects.parent_child_manage`, `objects.parent_child_timeline_keys` |
| `story_export_pack` | `story.insert_current_take`, `story.reset_selected_clips`, `story.move_selected_clips_to_zero`, `scene.export_fbx` |
| `blender_transforms_pack` | `transform.move_camera_plane`, `transform.rotate_mouse_orbit`, `transform.scale_mouse_distance`, `transform.reset_translation`, `transform.reset_rotation`, `transform.reset_scale`, `transform.precision`, `ui.quick_favorites` |

---

## 1. Transform & 3D Viewport Tools (13)

| Feature ID | Nazwa | Typ | Hotkey / Skrót | Opis |
| --- | --- | --- | --- | --- |
| `viewer.foot_pin` | 3D Foot Pin | tool (native) | — (menu / QF) | Przypinanie stóp i palców w 3D (tryb Brush + Click & Range, kompensacja podeszwy HIK, oś Floor Y, podgląd na Timeline). |
| `viewer.rotation_motion_path` | Rotation Motion Path | tool (native) | — (menu / QF) | Nakładka 3D ścieżki rotacji (Aim Arc + Twist Ribbon, Mini-Triads, Orbit Trails, heatmapa prędkości i detekcja glitchy + pędzle Grab/Smooth). |
| `viewer.motion_path_smooth_brush` | Motion Path Smooth Brush | tool (native) | — (menu / QF) | Wygładzanie trajektorii 3D (XYZ w przestrzeni świata) pędzlem bezpośrednio w Viewporcie. |
| `viewer.motion_path_grab_brush` | Motion Path Grab Brush | tool (native) | — (menu / QF) | Rzeźbienie/przeciąganie łuków trajektorii 3D pędzlem w Viewporcie z blokadami osi/płaszczyzn. |
| `viewer.motion_path_brush` | Motion Path Brush | tool (native) | — (menu / QF) | Wspólny launcher pędzli Motion Path (Smooth/Grab). |
| `viewer.motion_path_time_offset` | Motion Path Time Offset | tool (native, resident) | `Shift+M` (resident) | Interaktywne przesuwanie czasowe łuku ruchu na ścieżce 3D. |
| `transform.move_camera_plane` | Move Along Camera View | command (native) | `G` (resident) | Przesuwanie obiektów i kluczy FCurve w płaszczyźnie kamery (z blokadami `X/Y/Z`, `Shift`/`Ctrl`, wpisywaniem liczb, HIK). |
| `transform.rotate_mouse_orbit` | Rotate by Mouse Orbit | command (native) | `R` (resident) | Obrót obiektów (orbit + trackball `R+R`) i tangentów FCurve. |
| `transform.scale_mouse_distance` | Scale by Mouse Distance | command (native) | `S` (resident) | Skalowanie obiektów i kluczy/tangentów FCurve od kursora. |
| `transform.reset_translation` | Reset Local Translation | command (native) | `Alt+G` | Zeruje `Lcl Translation` zaznaczonych obiektów. |
| `transform.reset_rotation` | Reset Local Rotation | command (native) | `Alt+R` | Zeruje `Lcl Rotation` zaznaczonych obiektów. |
| `transform.reset_scale` | Reset Local Scale | command (native) | — | Resetuje `Lcl Scaling` do `(1, 1, 1)`. |
| `transform.precision` | Transform Precision Policy | tool (native) | — | Panel/polityka precyzji (`Shift`) i snapowania (`Ctrl`) dla G/R/S. |

---

## 2. FCurves (18)

| Feature ID | Nazwa | Typ | Hotkey / Skrót | Opis |
| --- | --- | --- | --- | --- |
| `fcurves.contact_lock` | Stabilize Contacts (Foot Lock) | command (native) | — (menu / QF) | Wykrywa plateau kontaktu stopy w przestrzeni świata i stabilizuje ślizganie z kompensacją podeszwy HIK i łagodnymi przejściami. |
| `fcurves.knee_pop_soften` | Soften Knee Pops | command (native) | — (menu / QF) | Wykrywa i zmiękcza przeskoki/przeprosty kolan (Soft-IK margin, AUTO Hips/Foot, podgląd pików `[`/`]`). |
| `fcurves.limb_pop_sculpt` | Sculpt Limb Pop | command (native) | — (menu / QF) | Rzeźbienie przeskoku dowolnej kończyny HIK (ręce/nogi) suwakiem kątowym ±45° wokół bieżącej klatki. |
| `fcurves.smooth_brush` | FCurve Smooth Brush | tool (native) | — (menu / QF) | Pędzel wygładzający krzywe FCurve bezpośrednio na wykresie (multi-stroke, `Lock Selected`, 2D/1D). |
| `fcurves.grab_brush` | FCurve Grab Brush | tool (native) | — (menu / QF) | Pędzel chwytający/rzeźbiący klucze FCurve w stylu Blender Sculpt z profilami opadania i blokadami X/Y. |
| `fcurves.brush` | Curve Brush | tool (native) | — (menu / QF) | Wspólny launcher pędzli FCurve (Smooth/Grab). |
| `fcurves.flatten_keys` | Flatten FCurve Keys | command (native, resident) | `Shift+V` (resident) | Bipolarny suwak spłaszczania zaznaczonych kluczy + tryb `Tab` **Match Edge** z regulacją napięcia kółkiem. |
| `fcurves.warp_curve` | FCurve Virtual Warp Curve | tool (native, resident) | `Shift+W` (resident) | Wirtualny splajn kontrolny nad gęstą krzywą FCurve (edycja bez redukcji kluczy, commit na base lub warstwę Additive). |
| `fcurves.feather_neighbors` | Feather FCurve Neighbors | command (native) | — (menu / QF) | Wygładza przejścia sąsiednich niezaznaczonych kluczy do zaznaczonej wyspy (`Bridge Ease` / `Taubin Relax`). |
| `fcurves.smooth_keys` | Smooth Selected Keys | command (native) | — (menu / QF) | Interaktywny suwak wygładzania (`+`) / wyostrzania (`-`) wnętrza zaznaczonych kluczy (Hermite / Linear). |
| `fcurves.sync_loop_tangents` | Sync Loop Tangents | command (native) | — (menu / QF) | Synchronizuje wartości i tangenty na granicy pętli animacji (seamless loop). |
| `fcurves.add_key` | Add FCurve Key | command (native) | — (menu / QF) | Szybkie dodawanie klucza na widocznych krzywych FCurve. |
| `fcurves.tangents_menu` | Selected Key Tangents | command (legacy) | `V` | Menu kontekstowe tangentów (Break/Unbreak, Weighted, Aim Left/Right/Both). |
| `fcurves.select_displayed_keys` | Select Displayed FCurve Keys | command (legacy) | `L` | Zaznacza wszystkie klucze na aktualnie wyświetlanych krzywych. |
| `fcurves.infinite_repetition` | Set Infinite Repetition | command (legacy) | `Shift+E` | Ustawia powtarzalność (extrapolation) zaznaczonych krzywych FCurve. |
| `fcurves.apply_filter` | Apply Filter to Selected FCurves | command (legacy) | `Ctrl+Shift+C` | Szybkie nakładanie filtru (np. Butterworth/Key Reducing) na zaznaczone krzywe. |
| `fcurves.key_reducing_precision` | Key Reducing Precision Default | service (legacy, domyślnie OFF) | — | Ustawia domyślną precyzję filtra Key Reducing przy starcie. |

*(Uwaga: kategoria FCurves obejmuje powyższych 17 pozycji.)*

---

## 3. Objects / Scene & Dynamic Parenting (17)

| Feature ID | Nazwa | Typ | Hotkey / Skrót | Opis |
| --- | --- | --- | --- | --- |
| `scene.export_fbx` | Export FBX | command (native) | — (toolbar / menu) | Zapamiętywany w scenie eksport FBX wybranych hierarchii (Single Take lub All Takes, 1 take na plik). |
| `objects.parent_child_constraint` | Create Parent/Child Constraint | command (native, resident) | `Ctrl+P` (resident) | Dynamiczny Parent/Child + 1-klatkowy space switching + automatyczny HIK `Aux1` grab. |
| `objects.parent_child_manage` | Manage Parent/Child Constraint | command (native, resident) | `Alt+P` (resident) | Menu zarządzania constraintem: Unparent (Keep World), Release Grab (1f), Switch/Re-Snap, Key Offset T/R, Bake & Delete. |
| `objects.parent_child_timeline_keys` | Parent/Child Timeline Offset Keys | service (native, resident) | — | Pokazuje na Timeline klucze `Aux1`, wag i `IK Reach` dla zaznaczonego efektora HIK. |
| `objects.find_in_hierarchy` | Find Selected in Hierarchy | command (native) | — | Zaznacza/lokalizuje bieżący obiekt w hierarchii Navigatora/Schematic. |
| `scene.grid_axis_lines` | Grid Axis Lines Auto Start | service (native, resident) | — | Rysuje kolorowe linie osi X/Y/Z na siatce Viewportu. |
| `objects.rename_selected` | Rename Selected | command (legacy) | — | Szybka zmiana nazwy zaznaczonych obiektów (okienko dialogowe). |
| `objects.remove_selected` | Remove Selected Component | command (legacy) | — | Usuwa zaznaczone komponenty ze sceny. |
| `objects.set_namespace` | Set Namespace | command (legacy) | `Ctrl+N` | Nadaje namespace zaznaczonym obiektom. |
| `objects.remove_namespace` | Remove Namespace | command (legacy) | `Alt+N` | Usuwa namespace z zaznaczonych obiektów. |
| `objects.export_custom` | Export Custom | command (legacy) | `Alt+0` | Starszy skrypt eksportu zaznaczonych obiektów. |
| `objects.duplicate` | Duplicate | command (legacy) | `Shift+D` | Duplikuje zaznaczone obiekty w stylu Blendera. |
| `objects.hide` | Hide Selected Objects | command (legacy) | `H` | Ukrywa zaznaczone obiekty w Viewporcie. |
| `objects.unhide` | Unhide Objects | command (legacy) | `Alt+H` | Odkrywa ukryte obiekty. |
| `objects.change_type` | Change Selected Object Type | command (legacy) | `Ctrl+Q` | Zmienia typ zaznaczonego obiektu (np. Null / Marker). |
| `objects.add_asset` | Add Asset | command (legacy) | `Shift+A` | Menu dodawania obiektów/assetów w stylu `Shift+A` z Blendera. |
| `objects.lock_camera` | Lock Camera to Selected | command (legacy) | `Shift+F` | Blokuje/śledzi kamerą zaznaczony obiekt. |

---

## 4. Animation, Story & Timeline (21)

| Feature ID | Nazwa | Typ | Hotkey / Skrót | Opis |
| --- | --- | --- | --- | --- |
| `animation.render_side_front` | Fast Render | command (native) | — (toolbar / menu) | Błyskawiczny render aktywnego ujęcia z aktywnej kamery do `.mov` (wymaga `ffmpeg` w `PATH`). |
| `story.insert_current_take` | Insert Current Take to Story | command (native) | — (menu / Story) | Wstawia aktywny Take wybranej postaci prosto na ścieżkę Story. |
| `story.reset_selected_clips` | Reset and Align Selected Story Clips | command (native) | — (toolbar Story) | Zeruje pozycję klipu Story do `(0,0,0)` i wyrównuje kierunek do osi `Z+`. |
| `story.move_selected_clips_to_zero` | Move Selected Story Clips to Frame 0 | command (native) | — (toolbar Story) | Przesuwa zaznaczone klipy Story na klatkę `0`. |
| `story.bake_clips_to_takes` | Bake Story Clips to Takes | command (legacy) | `Shift+P` | Wypieka klipy Story do osobnych Take'ów. |
| `animation.toggle_layer_mute` | Toggle Current Animation Layer Mute | command (legacy) | `M` | Wycisza/odcisza aktywną warstwę animacji. |
| `pose.copy_selected` | Copy Selected Pose | command (legacy) | `Shift+C` | Kopiuje pozę zaznaczonych obiektów/efektorów. |
| `pose.paste_selected` | Paste Selected Pose | command (legacy) | `Shift+V` | Wkleja skopiowaną pozę. |
| `animation.timeline_toggle_alt_range` | Timeline: Toggle Alternate Range | command (native, resident) | — (QF Timeline) | Przełącza główny i zapasowy zakres klatek na Timeline (zapisywany w FBX per Take). |
| `animation.timeline_marker_labels` | Timeline Marker Labels | service (native, resident) | — | Wyświetla czytelne etykiety markerów czasowych na Timeline. |
| `animation.timeline_go_to_next_take` | Timeline: Go to Next Take | command (native) | `Alt+Down` | Przełącza na następny Take (z zapętleniem). |
| `animation.timeline_go_to_previous_take` | Timeline: Go to Previous Take | command (native) | `Alt+Up` | Przełącza na poprzedni Take. |
| `animation.timeline_step_forward_10_frames` | Timeline: Forward 10 Frames | command (native) | `Shift+Up` | Skok o +10 klatek. |
| `animation.timeline_step_backward_10_frames` | Timeline: Backward 10 Frames | command (native) | `Shift+Down` | Skok o -10 klatek. |
| `animation.timeline_go_to_take_start` | Timeline: Go to Take Start | command (native) | `Shift+Left` | Skok na początek Take'a. |
| `animation.timeline_go_to_take_end` | Timeline: Go to Take End | command (native) | `Shift+Right` | Skok na koniec Take'a. |
| `animation.timeline_step_forward_fps` | Timeline: Forward One Transport Second | command (native) | `Ctrl+Up` | Skok o +1 sekundę (wg bieżącego FPS). |
| `animation.timeline_step_backward_fps` | Timeline: Backward One Transport Second | command (native) | `Ctrl+Down` | Skok o -1 sekundę. |
| `animation.timeline_next_marker` | Timeline: Next Marker | command (native) | `Ctrl+Right` | Skok do następnego markera w bieżącym Take'u. |
| `animation.timeline_previous_marker` | Timeline: Previous Marker | command (native) | `Ctrl+Left` | Skok do poprzedniego markera. |
| `animation.timeline_add_local_marker` | Timeline: Add Local Marker | command (native) | `Ctrl+M` | Dodaje/usuwa lokalny marker na bieżącej klatce. |

---

## 5. Input, UI & Selection (12)

| Feature ID | Nazwa | Typ | Hotkey / Skrót | Opis |
| --- | --- | --- | --- | --- |
| `ui.motion_blender_topbar_menu` | Motion Blender Topbar Menu | service (native, resident) | — | Natywne menu górne **Motion Blender** (w paczkach automatycznie pokazuje tylko spakowane narzędzia). |
| `ui.quick_favorites` | Quick Favorites Menu | tool (native) | `Q` | Kontekstowe menu ulubionych narzędzi (osobne listy dla Viewer, FCurves, Timeline). |
| `selection.deselect_all` | Context-Aware Deselect All | service (native, resident) | `A` (resident) | Kontekstowe odznaczanie zależne od okna pod kursorem (Viewer / FCurves / Timeline / Navigator). |
| `viewer.toggle_global_local_reference` | Toggle Global/Local Reference | service (native, resident) | `X` (resident) | Przełącza tryb odniesienia Global/Local w Viewporcie. |
| `animation.playback_frame_mode_menu` | Playback Frame Mode Menu | service (native, resident) | `` ` `` (resident) | Szybkie menu trybu Snap/Play on Frames na Timeline. |
| `viewer.display_mode_menu` | Viewer Display Menu | service (native, resident, domyślnie OFF) | `Z` (resident) | Menu trybów wyświetlania Viewportu (Solid/Wire/X-Ray/Overlays). |
| `input.timeline_navigation_hotkeys` | Timeline Navigation Hotkeys | service (native, resident) | `Shift/Ctrl/Alt + strzałki`, `Ctrl+M` | Usługa rezydentna obsługująca wszystkie skróty nawigacji Timeline bez ActionScript. |
| `input.ctrl_wheel_frame_scrub` | Ctrl + Wheel Frame Scrub | service (native, resident) | `Ctrl+Wheel` | Przewijanie klatek animacji kółkiem myszy z wciśniętym `Ctrl`. |
| `input.ctrl_rmb_drag_scrub` | Ctrl + RMB Drag Smooth Scrub | service (native, resident) | `Ctrl+RMB Drag` | Płynne przewijanie Timeline przeciąganiem `Ctrl+PPM`. |
| `input.alt_wheel_preview_speed` | Alt + Wheel Preview Speed | service (native, resident) | `Alt+Wheel` | Regulacja prędkości odtwarzania kółkiem myszy z `Alt`. |
| `input.character_keying_hotkeys` | Character Keying Mode Hotkeys (1/2/3) | service (native, resident) | `1/2/3` | Szybkie przełączanie trybu kluczowania HIK (`Full Body` / `Body Part` / `Selection`). |
| `input.block_alt_menu_focus` | Block Alt Menu Focus | service (native, resident) | — | Blokuje przypadkowe przejmowanie fokusu przez pasek menu Windows po puszczeniu `Alt`. |
| `ui.save_options_templates` | Save Templates / Pasted Path Save As | service (native, resident) | — | Zapamiętywane szablony opcji zapisu FBX oraz szybkie wklejanie ścieżek w Save As. |

*(Uwaga: kategoria Input/UI + Selection obejmuje powyższych 13 pozycji.)*

---

## 6. Pickers (2)

| Feature ID | Nazwa | Typ | Hotkey / Skrót | Opis |
| --- | --- | --- | --- | --- |
| `pickers.full_body` | Custom Full Body Bone Picker | tool (legacy, resident) | — | Skalowalny picker całego ciała z multi-select IK/FK, pinowaniem i obsługą kręgosłupa/palców. |
| `pickers.hand` | Custom Hand Bone Picker | tool (legacy, resident) | — | Dedykowany picker dłoni i palców. |

---

## 7. Developer / Debug (3 — zazwyczaj pomijane w paczkach dla innych)

| Feature ID | Nazwa | Typ | Hotkey / Skrót | Opis |
| --- | --- | --- | --- | --- |
| `developer.codex_bridge` | Codex MotionBuilder Bridge | service (native) | — | Lokalny mostek plikowy dla Codex CLI. |
| `developer.antigravity_bridge` | Antigravity MotionBuilder Bridge | service (native, resident) | — | Lokalny mostek plikowy dla Antigravity AI. |
| `developer.camera_viewport_debug` | Camera Viewport Debug | service (legacy, domyślnie OFF) | — | Narzędzie diagnostyczne kamery/viewportu. |
