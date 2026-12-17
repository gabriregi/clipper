"""WP-15: testi dei post per piattaforma (ADR 0019). Nessuna rete: `FakeProvider`."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from clipper.contracts import ClipMetadata, Platform
from clipper.llm import FakeProvider
from clipper.metadata import (
    MetadataConfig,
    MetadataRejectedError,
    PostDraft,
    compose,
    finalize,
    generate_metadata,
    normalize_hashtag,
    write_post_files,
)
from clipper.metadata.claims import numbers_in, support, unsupported_claims, unsupported_numbers
from clipper.metadata.config import PostExample
from clipper.metadata.generate import problems_in, system_prompt
from clipper.metadata.posts import clean_hook_variants, strip_hashtags, truncate

ROOT = Path(__file__).resolve().parents[2]
CONFIG = MetadataConfig.from_config(ROOT / "config")
# Trascrizione della clip su cui i testi di `draft()` sono tutti verificabili.
CLIP = (
    "Studiare di notte sembra produttivo ma non funziona. Dormire aiuta la memoria: "
    "il trucco che uso per studiare meno ore è andare a letto presto."
)


def raw_config() -> dict[str, Any]:
    import yaml

    data: dict[str, Any] = yaml.safe_load((ROOT / "config" / "metadata.yaml").read_text("utf-8"))
    return data


def draft(**overrides: Any) -> PostDraft:
    data: dict[str, Any] = {
        "youtube_title": "Perché studiare di notte non funziona",
        "youtube_caption": "Il trucco che uso per studiare meno ore.",
        "tiktok_caption": "Tu studi di notte? #studio",
        "instagram_caption": "Studiare di notte sembra produttivo. Non lo è.",
        "hashtags_broad": ["#studio", "università"],
        "hashtags_niche": ["#metodo di studio", "#fyp", "#Shorts", "#Studio"],
        "claims": ["dormire aiuta la memoria"],
        "hook_variants": ["Studiare di notte ti frega", "#fyp Il trucco per studiare meno"],
    }
    return PostDraft(**(data | overrides))


def with_config(**changes: Any) -> MetadataConfig:
    return dataclasses.replace(CONFIG, **changes)


# --- config ---------------------------------------------------------------------


def test_config_from_repo() -> None:
    assert set(CONFIG.platforms) == set(Platform)
    assert "#Shorts" in CONFIG.platforms[Platform.YOUTUBE].required_hashtags
    assert "#fyp" in CONFIG.blocklist


def test_config_requires_every_platform() -> None:
    data = raw_config()
    del data["platforms"]["tiktok"]
    with pytest.raises(ValueError, match="tiktok"):
        MetadataConfig.from_dict(data)


def test_required_hashtags_must_fit() -> None:
    data = raw_config()
    data["platforms"]["youtube"]["max_hashtags"] = 0
    with pytest.raises(ValueError, match="required_hashtags"):
        MetadataConfig.from_dict(data)


# --- pulizia --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("#studio", "#studio"),
        ("studio", "#studio"),
        ("# Dieta Mediterranea!", "#DietaMediterranea"),
        ("##università", "#università"),
        ("#", None),
        ("  !!  ", None),
    ],
)
def test_normalize_hashtag(raw: str, expected: str | None) -> None:
    assert normalize_hashtag(raw) == expected


def test_strip_hashtags_keeps_the_text() -> None:
    assert strip_hashtags("Tu studi di notte? #studio #fyp") == "Tu studi di notte?"
    assert strip_hashtags("Prima riga #a\n\n\n\nSeconda") == "Prima riga\n\nSeconda"


def test_truncate_on_word_boundary() -> None:
    assert truncate("uno due tre quattro", 100) == "uno due tre quattro"
    cut = truncate("uno due tre quattro cinque", 14)
    assert len(cut) <= 14
    assert cut == "uno due tre…"


def test_finalize_cleans_hashtags_and_captions() -> None:
    meta = finalize(draft(), CONFIG, "Il titolo sul video")
    assert isinstance(meta, ClipMetadata)
    tags = [*meta.hashtags.niche, *meta.hashtags.broad]
    assert "#fyp" not in [t.lower() for t in tags]  # blocklist
    assert "#shorts" not in [t.lower() for t in tags]  # lo aggiunge solo YouTube
    assert len({t.lower() for t in tags}) == len(tags)  # nessun doppione (#studio / #Studio)
    assert "#metododistudio" in [t.lower() for t in tags]
    assert "#" not in meta.captions.tiktok  # hashtag tolti dal testo
    assert meta.hook_text == "Il titolo sul video"


def test_empty_texts_fall_back_to_the_on_screen_title() -> None:
    meta = finalize(draft(tiktok_caption="#solo #hashtag", youtube_title=""), CONFIG, "Titolo")
    assert meta.captions.tiktok == "Titolo"
    assert meta.titles.youtube == "Titolo"


# --- composizione (criteri di accettazione WP-15) -------------------------------


def test_shorts_only_on_youtube() -> None:
    meta = finalize(draft(instagram_caption="Guarda #Shorts"), CONFIG, "T")
    posts = compose(meta, CONFIG)
    assert "#Shorts" in posts[Platform.YOUTUBE].hashtags
    assert "#Shorts" in posts[Platform.YOUTUBE].text
    for platform in (Platform.TIKTOK, Platform.INSTAGRAM):
        assert "#shorts" not in posts[platform].text.lower()


def test_disclosure_present_when_required() -> None:
    config = with_config(required_disclosures=("#adv",))
    posts = compose(finalize(draft(), config, "T"), config)
    for post in posts.values():
        assert post.text.endswith("#adv")


def test_lengths_and_hashtag_counts_respect_the_rules() -> None:
    long = "parola " * 400
    config = with_config(call_to_action="Seguimi per altri consigli")
    meta = finalize(
        draft(
            youtube_title=long, youtube_caption=long, tiktok_caption=long, instagram_caption=long
        ),
        config,
        "T",
    )
    for platform, post in compose(meta, config).items():
        rules = config.platforms[platform]
        assert len(post.text) <= rules.caption_max_chars
        assert len(post.hashtags) <= rules.max_hashtags
        if rules.title_max_chars is not None:
            assert post.title is not None
            assert len(post.title) <= rules.title_max_chars
        else:
            assert post.title is None


def test_call_to_action_only_on_tiktok_and_instagram() -> None:
    config = with_config(call_to_action="Seguimi!")
    posts = compose(finalize(draft(), config, "T"), config)
    assert "Seguimi!" not in posts[Platform.YOUTUBE].text
    assert "Seguimi!" in posts[Platform.TIKTOK].text
    assert "Seguimi!" in posts[Platform.INSTAGRAM].text


# --- generazione con l'LLM ------------------------------------------------------


def test_generate_returns_valid_metadata() -> None:
    fake = FakeProvider(lambda s, u, schema: draft())
    meta = generate_metadata(fake, CLIP, "Titolo", CONFIG, transcript_language="it")
    assert meta.titles.youtube.startswith("Perché")
    [call] = fake.calls
    assert call.schema is PostDraft
    assert "andare a letto presto" in call.user
    assert "Titolo" in call.user


def test_blocklisted_word_triggers_a_retry_with_feedback() -> None:
    config = with_config(blocklist=CONFIG.blocklist | {"gratis"})
    fake = FakeProvider(
        script=[draft(instagram_caption="Corso gratis!"), draft()],
    )
    meta = generate_metadata(fake, CLIP, "T", config)
    assert "gratis" not in meta.captions.instagram
    assert len(fake.calls) == 2
    assert "gratis" in fake.calls[1].user


def test_rejected_after_max_retries() -> None:
    config = with_config(blocklist=CONFIG.blocklist | {"gratis"}, max_retries=2)
    fake = FakeProvider(lambda s, u, schema: draft(tiktok_caption="Tutto gratis"))
    with pytest.raises(MetadataRejectedError, match="gratis"):
        generate_metadata(fake, CLIP, "T", config)
    assert len(fake.calls) == 3  # 1 + 2 retry


def test_system_prompt_language_and_creator() -> None:
    config = with_config(creator_description="studente che parla di studio", language="auto")
    prompt = system_prompt(config, "it")
    assert "studente che parla di studio" in prompt
    assert "Lingua: Italian." in prompt
    assert "Lingua: English." in system_prompt(with_config(language="en"), "it")


# --- lingua (ADR 0022) ------------------------------------------------------------

ENGLISH_CLIP = (
    "Apple had already canceled it in 2019. To make up for those wasted years, I decided "
    "to build my own AirPower, even better, as big as a desk."
)


def english_draft(**overrides: Any) -> PostDraft:
    data: dict[str, Any] = {
        "youtube_title": "I built the AirPower that Apple canceled",
        "youtube_caption": "Apple canceled AirPower in 2019, so I decided to build my own.",
        "tiktok_caption": "Would you use a desk that charges everything?",
        "instagram_caption": "Apple gave up on AirPower. I built one as big as a desk.",
        "hashtags_broad": ["#tech"],
        "hashtags_niche": ["#airpower"],
        "claims": ["Apple canceled AirPower in 2019"],
        "hook_variants": ["Apple canceled it, so I built it"],
    }
    return PostDraft(**(data | overrides))


def test_language_named_in_both_prompts() -> None:
    fake = FakeProvider(script=[english_draft()])
    generate_metadata(fake, ENGLISH_CLIP, "T", CONFIG, transcript_language="en")
    [call] = fake.calls
    assert "Lingua: English." in call.system
    assert call.user.endswith("in English.")


def test_italian_texts_on_english_video_are_rewritten() -> None:
    # Output reale del modello su un video in inglese (test_mio5, clip_01).
    italian = english_draft(
        youtube_title="Ho costruito l'AirPower che Apple ha cancellato",
        instagram_caption="Apple ha cancellato il suo progetto AirPower nel 2019, quindi ho "
        "deciso di costruirlo io.",
        claims=[],
    )
    fake = FakeProvider(script=[italian, english_draft()])
    meta = generate_metadata(fake, ENGLISH_CLIP, "T", CONFIG, transcript_language="en")
    assert meta.titles.youtube == "I built the AirPower that Apple canceled"
    retry = fake.calls[1].user
    assert "non sono in English: titolo YouTube, caption instagram" in retry


def test_missing_on_screen_title_falls_back_to_generated_title() -> None:
    meta = finalize(english_draft(), CONFIG, "")
    assert meta.hook_text == "I built the AirPower that Apple canceled"


# --- verifica sulla trascrizione (ADR 0021) -------------------------------------


def test_claim_supported_by_transcript_despite_inflections() -> None:
    assert support("Dormire aiuta la memoria", CLIP, CONFIG.claims) == 1.0
    # "studiato"/"studiare" e "notti"/"notte" coincidono sulle prime lettere
    assert support("Ha studiato di notti", CLIP, CONFIG.claims) == 1.0
    assert support("di e la", CLIP, CONFIG.claims) == 1.0  # nessuna parola di contenuto


def test_invented_claim_is_unsupported() -> None:
    claims = ["Dormire aiuta la memoria", "Harvard ha dimostrato che la caffeina triplica i voti"]
    assert unsupported_claims(claims, CLIP, CONFIG.claims) == [claims[1]]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ho perso 10 kg in 3 mesi", {"10", "3"}),
        ("costa 1.000 euro, anzi 1,000", {"1000"}),
        ("2,5 ore o 2.5", {"2.5"}),
        ("tre errori e dieci minuti", {"3", "10"}),
        ("studio2026 senza numeri isolati", set()),
    ],
)
def test_numbers_in(text: str, expected: set[str]) -> None:
    assert numbers_in(text) >= expected
    if not expected:
        assert numbers_in(text) == set()


def test_numbers_must_come_from_the_transcript() -> None:
    transcript = "ho studiato tre ore al giorno per 30 giorni"
    assert unsupported_numbers(["3 ore al giorno", "per 30 giorni"], transcript) == []
    assert unsupported_numbers(["5 ore al giorno", "100% garantito"], transcript) == ["100", "5"]


def test_problems_list_every_kind_of_error() -> None:
    config = with_config(blocklist=CONFIG.blocklist | {"gratis"})
    meta = finalize(
        draft(
            tiktok_caption="Corso gratis: 7 giorni per cambiare",
            claims=["Einstein dormiva dodici ore"],
        ),
        config,
        "T",
    )
    problems = problems_in(meta, CLIP, config)
    assert len(problems) == 3
    assert "gratis" in problems[0]
    assert "Einstein" in problems[1]
    assert problems[2].endswith(": 7")


def test_claims_check_can_be_disabled() -> None:
    config = with_config(claims=dataclasses.replace(CONFIG.claims, enabled=False))
    meta = finalize(draft(claims=["Einstein dormiva dodici ore"]), config, "T")
    assert problems_in(meta, CLIP, config) == []


def test_invented_fact_triggers_retry_then_passes() -> None:
    fake = FakeProvider(
        script=[draft(youtube_title="Studiare 5 ore di notte", claims=["Lo dice Harvard"]), draft()]
    )
    meta = generate_metadata(fake, CLIP, "T", CONFIG)
    assert meta.titles.youtube.startswith("Perché")
    retry = fake.calls[1].user
    assert "Lo dice Harvard" in retry
    assert "numeri che nella trascrizione non ci sono: 5" in retry


def test_invented_fact_rejected_after_max_retries() -> None:
    fake = FakeProvider(lambda s, u, schema: draft(claims=["Harvard lo ha dimostrato"]))
    with pytest.raises(MetadataRejectedError, match="Harvard"):
        generate_metadata(fake, CLIP, "T", CONFIG)
    assert len(fake.calls) == CONFIG.max_retries + 1


# --- ganci alternativi e few-shot -----------------------------------------------


def test_hook_variants_cleaned() -> None:
    variants = clean_hook_variants(
        [
            "Il titolo sul video!",
            "#fyp Studiare di notte ti frega davvero sempre e comunque ogni volta",
            "studiare di notte ti frega davvero sempre e comunque",
            "",
            "Terzo gancio",
        ],
        "Il titolo sul video",
        count=2,
        max_words=8,
    )
    assert variants == ("Studiare di notte ti frega davvero sempre e", "Terzo gancio")


def test_finalize_keeps_hook_variants_in_metadata() -> None:
    meta = finalize(draft(), CONFIG, "Il titolo sul video")
    assert meta.hook_variants == ("Studiare di notte ti frega", "Il trucco per studiare meno")
    none = finalize(draft(), with_config(hook_variants=0), "T")
    assert none.hook_variants == ()


def test_prompt_asks_for_variants_and_shows_examples() -> None:
    config = with_config(
        examples=(
            PostExample(youtube_title="Ho dormito 9 ore per un mese"),
            PostExample(tiktok_caption="Voi quanto dormite?", instagram_caption="Spoiler: poco."),
        )
    )
    prompt = system_prompt(config, "it")
    assert "2 ganci alternativi" in prompt
    assert "1.\n  Titolo YouTube: Ho dormito 9 ore per un mese" in prompt
    assert "Caption TikTok: Voi quanto dormite?" in prompt
    assert "Esempi" not in system_prompt(CONFIG, "it")  # nessun esempio in config


def test_examples_config_validation() -> None:
    data = raw_config()
    data["examples"] = [{"tiktok_caption": "Voi quanto dormite?"}]
    assert MetadataConfig.from_dict(data).examples == (
        PostExample(tiktok_caption="Voi quanto dormite?"),
    )
    data["examples"] = [{"youtube_title": "  "}]
    with pytest.raises(ValueError, match="almeno uno"):
        MetadataConfig.from_dict(data)
    data["examples"] = [{"youtube_title": f"t{i}"} for i in range(11)]
    with pytest.raises(ValueError, match="massimo 10"):
        MetadataConfig.from_dict(data)


def test_post_files_include_hook_variants(tmp_path: Path) -> None:
    meta = finalize(draft(), CONFIG, "Titolo")
    write_post_files(tmp_path, tmp_path / "clip_00.mp4", meta, compose(meta, CONFIG))
    data = json.loads((tmp_path / "clip_00.post.json").read_text("utf-8"))
    assert data["metadata"]["hook_variants"] == list(meta.hook_variants)
    txt = (tmp_path / "clip_00.post.txt").read_text("utf-8")
    assert "GANCI ALTERNATIVI" in txt
    assert "- Studiare di notte ti frega" in txt


# --- file -----------------------------------------------------------------------


def test_write_post_files(tmp_path: Path) -> None:
    meta = finalize(draft(), CONFIG, "Titolo")
    posts = compose(meta, CONFIG)
    json_path = write_post_files(tmp_path, tmp_path / "clip_00.mp4", meta, posts)
    assert json_path.name == "clip_00.post.json"
    data = json.loads(json_path.read_text("utf-8"))
    assert data["clip"] == "clip_00.mp4"
    assert set(data["posts"]) == {"youtube", "tiktok", "instagram"}
    assert data["posts"]["youtube"]["title"]
    ClipMetadata.model_validate(data["metadata"])
    txt = (tmp_path / "clip_00.post.txt").read_text("utf-8")
    assert "===== YOUTUBE =====" in txt
    assert "Titolo:" in txt


# --- pipeline -------------------------------------------------------------------


@pytest.mark.skipif(__import__("shutil").which("ffmpeg") is None, reason="ffmpeg non installato")
def test_process_video_writes_post_files(fixtures_dir: Path, tmp_path: Path) -> None:
    from clipper.processing.asr import ASRConfig
    from clipper.processing.candidates import CandidateConfig
    from clipper.processing.captions import BrandConfig
    from clipper.processing.pipeline import process_video
    from clipper.processing.render import LoudnormConfig, RenderConfig
    from clipper.processing.scoring import BoundaryChoice, ClipJudgement, ScoringConfig
    from tests.unit.processing.test_pipeline import StubASR

    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        if schema is BoundaryChoice:
            return BoundaryChoice(start_sentence=1, end_sentence=1, reason="corta")
        if schema is PostDraft:
            return draft(claims=[])  # la trascrizione finta non parla di sonno
        return ClipJudgement(
            hook_strength=80,
            standalone_coherence=80,
            emotional_peak=80,
            payoff=80,
            virality=80,
            reason="ok",
            hook_text="Titolo dal modello",
        )

    outputs = process_video(
        fixtures_dir / "speech.mp4",
        tmp_path,
        ffmpeg_bin="ffmpeg",
        asr_config=ASRConfig.from_config(ROOT / "config", has_cuda=False),
        candidate_config=CandidateConfig(15, 60, 1.0),
        scoring_config=ScoringConfig.from_config(ROOT / "config"),
        brand=BrandConfig.from_config(ROOT / "config"),
        render_config=RenderConfig(30, 28, 128, LoudnormConfig(-14, -1.5, 11), "libx264"),
        asr_provider=StubASR(
            text=" ".join(f"Frase numero {i} abbastanza breve." for i in range(8))
        ),
        llm=FakeProvider(respond),
        # Transcript finto in italiano: i testi di `draft()` sono in italiano.
        metadata_config=with_config(language="it"),
        max_clips=1,
    )
    assert len(outputs) == 1
    assert (tmp_path / "clip_00.post.json").exists()
    assert (tmp_path / "clip_00.post.txt").exists()
    report = json.loads((tmp_path / "scores.json").read_text("utf-8"))
    assert report["selected"][0]["post"] == "clip_00.post.json"


# --- contesto del video intero (ADR 0023) -----------------------------------------


def without_claims(draft_: PostDraft) -> PostDraft:
    return draft_.model_copy(update={"claims": []})


def test_video_context_reaches_the_prompt_and_supports_the_premise() -> None:
    context = "a desk that wirelessly charges your phone anywhere, built by the creator"
    premise = english_draft(
        youtube_caption="I built a desk that charges your phone anywhere.",
        claims=["the creator built a desk that charges your phone"],
    )
    clip = "Press it and the desk lights up. A timer appears under your phone."

    fake = FakeProvider(script=[premise])
    generate_metadata(fake, clip, "T", CONFIG, transcript_language="en", video_context=context)
    [call] = fake.calls
    assert call.user.startswith("Di cosa parla il video intero")
    assert context in call.user

    # Senza contesto la stessa premessa non è verificabile sulla sola clip: retry.
    fake = FakeProvider(script=[premise, without_claims(premise)])
    generate_metadata(fake, clip, "T", CONFIG, transcript_language="en")
    assert len(fake.calls) == 2
