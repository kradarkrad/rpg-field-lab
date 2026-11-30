# RPG Field Lab

RPG Field Lab は、画面認識・移動・戦闘・アイテム取得を検証できる、グリッド式RPGのローカルテスト環境です。Windows 上で付属のテスト画面を起動し、画面に表示された敵、ドロップ品、HP などを読み取って操作します。

## セットアップ

Windows と Python 3.10 以上が必要です。リポジトリのルートで、PowerShell から次のコマンドを実行します。

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

## 戦闘と拾得を試す

```powershell
.\.venv\Scripts\python.exe -m rpg_field_lab.hunt_window
```

1. 「再現ケース」で「通常・地面から拾得」を選びます。
2. 「取得対象」で「訓練素材」を選び、「狩りを開始」を押します。
3. 画面で敵への接近、攻撃、討伐、ドロップ品の拾得を確認します。

「停止」ボタンまたは `Esc` で終了できます。テスト画面がフォーカスを失ったときや、設定した討伐数・稼働時間に達したときも停止します。回復、同行者の状態、素材と結晶の選別、巡回の例は [再現ケースの使い方](docs/scenarios.md) を参照してください。

## 移動と画面認識を試す

```powershell
.\.venv\Scripts\python.exe -m rpg_field_lab.test_window
```

フィールドをクリックすると青い円が移動します。「自動移動を開始」を押すと、画面上の目印を読み取って移動します。テスト画面を表示した状態で次のコマンドを実行すると、認識結果を確認できます。

```powershell
.\.venv\Scripts\python.exe -m rpg_field_lab.recognition --live
```

## 実行結果を確認する

戦闘と拾得のイベントは `logs/hunt.jsonl`、自動移動のイベントは `logs/auto-move.jsonl` に記録されます。戦闘のレポートでは、実行ごとの討伐数、取得数、回復回数、巡回地点への到着数、停止理由を確認できます。

```powershell
.\.venv\Scripts\python.exe -m rpg_field_lab.hunt_report
```

## テスト

ユニットテストと、Windows 上でテスト画面を描画・キャプチャして操作を確認するテストを用意しています。ウィンドウのテスト中は、アプリが切り替えるフォーカスをそのままにして実行してください。

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe .\tests\verify_windows.py
.\.venv\Scripts\python.exe .\tests\verify_hunt_windows.py
```
