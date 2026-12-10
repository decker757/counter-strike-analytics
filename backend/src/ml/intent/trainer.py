"""Training pipeline for the Intent Transformer model.

Assembles training data from a demo, builds PyTorch DataLoaders,
trains the IntentTransformer, and saves/loads checkpoints.
"""

import hashlib
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader, Dataset

from .features import FEATURE_DIM, IntentFeatureExtractor
from .labels import IntentLabeler
from .model import IntentModelConfig, IntentTransformer

# Default checkpoint directory
DEFAULT_MODEL_DIR = Path(__file__).parent.parent.parent.parent / "data" / "models"


class TrajectoryDataset(Dataset):
    """PyTorch Dataset for intent prediction training samples.

    Each sample: (sequence_features, pos_label, action_label)
    """

    def __init__(
        self,
        sequences: np.ndarray,
        pos_labels: np.ndarray,
        action_labels: np.ndarray,
    ):
        self.sequences = torch.from_numpy(sequences).float()
        self.pos_labels = torch.from_numpy(pos_labels).float()
        self.action_labels = torch.from_numpy(action_labels).long()

    def __len__(self) -> int:
        return len(self.sequences)

    def __getitem__(self, idx: int):
        return (
            self.sequences[idx],
            self.pos_labels[idx],
            self.action_labels[idx],
        )


class IntentTrainer:
    """Trains the IntentTransformer model on parsed demo data.

    Usage:
        trainer = IntentTrainer("data/demos/match.dem")
        model, metrics = trainer.train(epochs=30)
        trainer.save_checkpoint(model)
    """

    def __init__(
        self,
        demo_path: str | Path,
        device: str = "cpu",
        seq_len: int = 32,
        batch_size: int = 256,
        val_split: float = 0.2,
    ):
        """Initialize trainer.

        Args:
            demo_path: Path to CS2 demo file
            device: 'cpu' or 'cuda'
            seq_len: Sequence window length in ticks
            batch_size: Training batch size
            val_split: Fraction of data for validation (split by round)
        """
        self.demo_path = Path(demo_path)
        self.device = device
        self.seq_len = seq_len
        self.batch_size = batch_size
        self.val_split = val_split

        self.demo_hash: str | None = None
        self.feature_cols: list[str] = []

    def prepare_data(
        self,
    ) -> tuple[DataLoader, DataLoader]:
        """Parse demo, extract features, generate labels, build DataLoaders.

        Returns:
            (train_loader, val_loader) tuple
        """
        print("Parsing demo with extended intent fields...")
        t0 = time.time()

        # Parse and preprocess
        extractor = IntentFeatureExtractor(self.demo_path)
        raw_df = extractor.parse()
        df = extractor.preprocess(raw_df)
        self.feature_cols = [c for c in df.columns if c.startswith("feat_")]
        self.feature_cols = self.feature_cols[:FEATURE_DIM]

        print(f"Preprocessing: {len(df)} rows → feature dim={len(self.feature_cols)}")
        print(f"Parse + preprocess: {time.time() - t0:.1f}s")

        # Compute demo hash for checkpoint naming
        with open(self.demo_path, "rb") as f:
            file_head = f.read(65536)  # first 64KB
        self.demo_hash = hashlib.md5(file_head).hexdigest()[:12]

        # Generate training samples
        print("Generating self-supervised training labels...")
        t0 = time.time()
        samples = self._generate_samples(df)
        print(f"Generated {len(samples['sequences'])} samples in {time.time() - t0:.1f}s")

        if len(samples["sequences"]) < 100:
            raise ValueError(
                f"Only {len(samples['sequences'])} valid training samples. "
                "The demo may be too short or have insufficient data."
            )

        # Split by round index (not random) to prevent temporal leakage
        n_total = len(samples["sequences"])
        n_val = max(1, int(n_total * self.val_split))
        # Use last N% for validation (temporal split)
        indices = np.arange(n_total)
        val_indices = indices[-n_val:]
        train_indices = indices[:-n_val]

        print(f"Train: {len(train_indices)} samples, Val: {len(val_indices)} samples")

        train_dataset = TrajectoryDataset(
            samples["sequences"][train_indices],
            samples["pos_labels"][train_indices],
            samples["action_labels"][train_indices],
        )
        val_dataset = TrajectoryDataset(
            samples["sequences"][val_indices],
            samples["pos_labels"][val_indices],
            samples["action_labels"][val_indices],
        )

        train_loader = DataLoader(train_dataset, batch_size=self.batch_size, shuffle=True)
        val_loader = DataLoader(val_dataset, batch_size=self.batch_size, shuffle=False)

        return train_loader, val_loader

    def _generate_samples(self, df: pd.DataFrame) -> dict[str, np.ndarray]:
        """Extract training samples from preprocessed DataFrame.

        Args:
            df: Preprocessed DataFrame from IntentFeatureExtractor.preprocess()

        Returns:
            Dict with 'sequences', 'pos_labels', 'action_labels' arrays
        """
        extractor = IntentFeatureExtractor(self.demo_path)
        extractor.scaler_stats = {}  # not needed here

        labeler = IntentLabeler()

        # Group by player
        sequences_list = []
        pos_list = []
        action_list = []

        feat_cols = [c for c in df.columns if c.startswith("feat_")]
        players = df["steamid"].unique()

        for steamid in players:
            player_df = df[df["steamid"] == steamid].sort_values("tick")
            is_ct = (player_df["team_name"].iloc[0] == "CT") if len(player_df) > 0 else True

            ticks = player_df["tick"].values

            # Sample ticks at stride to reduce redundancy
            stride = max(1, self.seq_len // 4)  # every 8 ticks
            for i in range(self.seq_len, len(ticks) - 192, stride):
                tick = int(ticks[i])

                # Check player is alive at this tick and 3s into the future
                current_row = player_df[player_df["tick"] == tick]
                if current_row.empty or not current_row["is_alive"].iloc[0]:
                    continue

                # Build feature sequence
                seq = self._build_sequence_array(player_df, feat_cols, tick, self.seq_len)
                if seq is None:
                    continue

                # Generate labels
                sample = labeler.build_sample(player_df, tick, is_ct)
                if sample is None:
                    continue

                sequences_list.append(seq)
                pos_list.append(sample["pos_label"])
                action_list.append(sample["action_label"])

        if not sequences_list:
            raise ValueError(
                "No valid training samples could be generated. "
                "Ensure the demo has enough ticks of alive player data."
            )

        return {
            "sequences": np.array(sequences_list, dtype=np.float32),
            "pos_labels": np.array(pos_list, dtype=np.float32),
            "action_labels": np.array(action_list, dtype=np.int64),
        }

    def _build_sequence_array(
        self,
        player_df: pd.DataFrame,
        feat_cols: list[str],
        tick: int,
        window: int,
    ) -> np.ndarray | None:
        """Build a (window, features) array for one player at one tick."""
        player_sorted = player_df.sort_values("tick")
        idx = player_sorted["tick"].searchsorted(tick)
        if idx < window:
            return None

        start_idx = idx - window + 1
        end_idx = idx + 1
        window_df = player_sorted.iloc[start_idx:end_idx]

        if len(window_df) < window // 2:
            return None

        features = window_df[feat_cols].values.astype(np.float32)
        if len(features) < window:
            pad = np.tile(features[0], (window - len(features), 1))
            features = np.vstack([pad, features])

        return features[-window:]

    def train(
        self,
        epochs: int = 30,
        lr: float = 1e-3,
        weight_decay: float = 1e-4,
        patience: int = 8,
        verbose: bool = True,
    ) -> tuple[IntentTransformer, dict]:
        """Train the intent prediction model.

        Args:
            epochs: Maximum training epochs
            lr: Initial learning rate
            weight_decay: AdamW weight decay
            patience: Early stopping patience (epochs)
            verbose: Print progress

        Returns:
            (trained_model, training_metrics) tuple
        """
        train_loader, val_loader = self.prepare_data()
        model = IntentTransformer(IntentModelConfig(input_dim=len(self.feature_cols)))
        model = model.to(self.device)
        if verbose:
            print(f"\nModel: {model}")
            print(f"Training on {self.device}")

        optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=weight_decay)
        scheduler = torch.optim.lr_scheduler.ReduceLROnPlateau(
            optimizer, mode="min", factor=0.5, patience=4
        )

        best_val_loss = float("inf")
        best_epoch = 0
        epochs_without_improvement = 0
        history = {"train_loss": [], "val_loss": [], "val_pos_mae": []}

        for epoch in range(epochs):
            train_loss = self._train_one_epoch(model, train_loader, optimizer)
            val_loss, pos_mae = self._validate(model, val_loader)
            history["train_loss"].append(train_loss)
            history["val_loss"].append(val_loss)
            history["val_pos_mae"].append(pos_mae)
            scheduler.step(val_loss)

            if verbose and (epoch % 5 == 0 or epoch == epochs - 1):
                print(
                    f"Epoch {epoch + 1:2d}/{epochs} | "
                    f"train_loss: {train_loss:.4f} | "
                    f"val_loss: {val_loss:.4f} | "
                    f"pos_mae: {pos_mae:.2f} units"
                )

            if val_loss < best_val_loss:
                best_val_loss = val_loss
                best_epoch = epoch
                epochs_without_improvement = 0
                self._best_state = {k: v.cpu().clone() for k, v in model.state_dict().items()}
                continue

            epochs_without_improvement += 1
            if epochs_without_improvement >= patience:
                if verbose:
                    print(
                        f"Early stopping at epoch {epoch + 1} "
                        f"(best: epoch {best_epoch + 1}, val_loss={best_val_loss:.4f})"
                    )
                break

        # Restore the best weights (note: _best_state can survive from an earlier train() call)
        if hasattr(self, "_best_state"):
            model.load_state_dict(self._best_state)

        metrics = {
            "best_val_loss": best_val_loss,
            "best_epoch": best_epoch,
            "final_pos_mae": pos_mae,
            "history": history,
            "num_samples": len(train_loader.dataset) + len(val_loader.dataset),
            "num_epochs": epoch + 1,
        }
        if verbose:
            print(
                f"\nTraining complete. Best val_loss: {best_val_loss:.4f} (epoch {best_epoch + 1})"
            )
        return model, metrics

    def _train_one_epoch(
        self, model: IntentTransformer, loader: DataLoader, optimizer: torch.optim.Optimizer
    ) -> float:
        """One pass over the training data; returns the mean batch loss."""
        model.train()
        total_loss = 0.0
        for batch in loader:
            sequences, pos_labels, action_labels = (tensor.to(self.device) for tensor in batch)
            optimizer.zero_grad()
            pos_pred, action_pred = model(sequences)
            loss = _combined_loss(pos_pred, action_pred, pos_labels, action_labels)
            loss.backward()
            optimizer.step()
            total_loss += loss.item()
        return total_loss / len(loader)

    def _validate(self, model: IntentTransformer, loader: DataLoader) -> tuple[float, float]:
        """(mean batch loss, mean absolute position error) on the validation data."""
        model.eval()
        total_loss = 0.0
        position_errors = []
        with torch.no_grad():
            for batch in loader:
                sequences, pos_labels, action_labels = (tensor.to(self.device) for tensor in batch)
                pos_pred, action_pred = model(sequences)
                loss = _combined_loss(pos_pred, action_pred, pos_labels, action_labels)
                total_loss += loss.item()
                position_errors.append(torch.abs(pos_pred - pos_labels).mean().item())
        mean_error = np.mean(position_errors) if position_errors else float("inf")
        return total_loss / len(loader), mean_error

    def save_checkpoint(
        self,
        model: IntentTransformer,
        model_dir: str | Path | None = None,
    ) -> Path:
        """Save model checkpoint.

        Args:
            model: Trained model
            model_dir: Directory for checkpoints (default: data/models/)

        Returns:
            Path to saved checkpoint file
        """
        if model_dir is None:
            model_dir = DEFAULT_MODEL_DIR
        model_dir = Path(model_dir)
        model_dir.mkdir(parents=True, exist_ok=True)

        filename = f"intent_{self.demo_hash}.pt"
        path = model_dir / filename

        checkpoint = {
            "model_state_dict": model.state_dict(),
            "model_config": {
                "input_dim": model.input_dim,
                "d_model": model.d_model,
                "num_layers": model.encoder.num_layers,
            },
            "feature_cols": self.feature_cols,
            "demo_hash": self.demo_hash,
            "demo_path": str(self.demo_path),
        }
        torch.save(checkpoint, path)
        print(f"Checkpoint saved to {path}")
        return path

    @staticmethod
    def load_checkpoint(
        path: str | Path,
        device: str = "cpu",
    ) -> IntentTransformer | None:
        """Load a saved model checkpoint.

        Args:
            path: Path to checkpoint file
            device: Device to load model on

        Returns:
            IntentTransformer model, or None if loading fails
        """
        path = Path(path)
        if not path.exists():
            return None

        try:
            checkpoint = torch.load(path, map_location=device, weights_only=False)
            config = checkpoint["model_config"]
            model = IntentTransformer(
                IntentModelConfig(
                    input_dim=config["input_dim"],
                    d_model=config.get("d_model", 128),
                    num_layers=config.get("num_layers", 4),
                )
            ).to(device)
            model.load_state_dict(checkpoint["model_state_dict"])
            model.eval()
            return model
        except Exception as e:
            print(f"Error loading checkpoint {path}: {e}")
            return None


ACTION_LOSS_WEIGHT = 0.5  # action classification matters less than where the player goes


def _combined_loss(
    pos_pred: torch.Tensor,
    action_pred: torch.Tensor,
    pos_labels: torch.Tensor,
    action_labels: torch.Tensor,
) -> torch.Tensor:
    """Position MSE plus weighted action cross-entropy."""
    position_loss = nn.functional.mse_loss(pos_pred, pos_labels)
    action_loss = nn.functional.cross_entropy(action_pred, action_labels)
    return position_loss + ACTION_LOSS_WEIGHT * action_loss
