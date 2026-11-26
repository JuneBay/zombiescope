# ZombieScope web app

Build and test commands are in the root `README.md`.

To publish the built site to the `gh-pages` branch, run from this folder (replace `<repository-name>` with the GitHub repository name):

```
BASE_PATH=/<repository-name>/ npm run build          # macOS and Linux shells
npm run deploy
```

```
$env:BASE_PATH="/<repository-name>/"; npm run build  # Windows PowerShell
npm run deploy
```
