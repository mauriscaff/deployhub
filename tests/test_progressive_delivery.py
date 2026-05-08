from app.services.progressive_delivery import apply_progressive_strategy


def test_apply_canary_strategy_converts_deployment_to_rollout() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo
spec:
  template:
    spec:
      containers:
        - name: app
          image: demo:dev
"""
    }

    result = apply_progressive_strategy(files, "canary", "demo", [10, 50, 100], "2m")
    text = result["k8s/deployment.yaml"].decode("utf-8")

    assert "apiVersion: argoproj.io/v1alpha1" in text
    assert "kind: Rollout" in text
    assert "canary:" in text
    assert "setWeight: 10" in text


def test_apply_blue_green_strategy_sets_active_service() -> None:
    files = {
        "k8s/deployment.yaml": b"""apiVersion: apps/v1
kind: Deployment
metadata:
  name: demo
spec:
  template:
    spec:
      containers:
        - name: app
          image: demo:dev
"""
    }

    result = apply_progressive_strategy(files, "blue-green", "demo")
    text = result["k8s/deployment.yaml"].decode("utf-8")

    assert "kind: Rollout" in text
    assert "blueGreen:" in text
    assert "activeService: demo" in text
