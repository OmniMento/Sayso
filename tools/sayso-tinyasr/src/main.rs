use std::env;
use std::error::Error;
use std::ffi::OsString;
use std::fs::File;
use std::io::{self, BufReader, Read, Write};
use std::path::Path;
use std::process::ExitCode;

use flate2::read::GzDecoder;
use hound::{SampleFormat, WavReader, WavSpec};
use tinyasr::{DEFAULT_BEAM, Files, Models, SAMPLE_RATE, Transcription, Word};

fn read_asset(path: &Path, limit: u64) -> io::Result<Vec<u8>> {
    let file = BufReader::new(File::open(path)?);
    let mut bytes = Vec::new();
    if path.extension().is_some_and(|extension| extension == "gz") {
        GzDecoder::new(file)
            .take(limit + 1)
            .read_to_end(&mut bytes)?;
    } else {
        file.take(limit + 1).read_to_end(&mut bytes)?;
    }
    if bytes.len() as u64 > limit {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "Asset is too large",
        ));
    }
    Ok(bytes)
}

fn append_pieces(text: &mut String, pieces: impl Iterator<Item = Vec<Word>>) {
    for word in pieces.flatten() {
        if !text.is_empty() && !word.join {
            text.push(' ');
        }
        text.push_str(&word.text);
    }
}

fn validate_wav(spec: WavSpec) -> Result<(), &'static str> {
    if spec.channels != 1
        || spec.sample_rate != SAMPLE_RATE
        || spec.bits_per_sample != 16
        || spec.sample_format != SampleFormat::Int
    {
        return Err("Audio must be a mono 16 kHz PCM16 WAV");
    }
    Ok(())
}

fn transcribe(
    model: &Path,
    vad: &Path,
    language: &str,
    audio: &Path,
) -> Result<String, Box<dyn Error>> {
    let mut wav = WavReader::open(audio)?;
    validate_wav(wav.spec())?;
    let asr = read_asset(model, 128 * 1024 * 1024)?;
    let vad = read_asset(vad, 8 * 1024 * 1024)?;
    let models = Models::load(Files {
        asr: &asr,
        vad: &vad,
    })?;
    let mut transcription = Transcription::new(&models, language, DEFAULT_BEAM)?;
    let mut text = String::new();
    let mut samples = wav.samples::<i16>();
    let mut chunk = Vec::with_capacity(SAMPLE_RATE as usize);
    loop {
        chunk.clear();
        for sample in samples.by_ref().take(SAMPLE_RATE as usize) {
            chunk.push(f32::from(sample?) / 32768.0);
        }
        if chunk.is_empty() {
            break;
        }
        transcription.push(&chunk);
        append_pieces(&mut text, transcription.by_ref());
    }
    transcription.finish();
    append_pieces(&mut text, transcription);
    Ok(text)
}

fn run() -> Result<(), Box<dyn Error>> {
    let mut model: Option<OsString> = None;
    let mut vad = None;
    let mut language = None;
    let mut audio = None;
    let mut args = env::args_os().skip(1);
    let usage = "Usage: sayso-tinyasr --model PATH --vad PATH --language CODE --audio PATH";
    while let Some(flag) = args.next() {
        let option = match flag.to_str() {
            Some("--model") => &mut model,
            Some("--vad") => &mut vad,
            Some("--language") => &mut language,
            Some("--audio") => &mut audio,
            _ => return Err(usage.into()),
        };
        if option.is_some() {
            return Err(usage.into());
        }
        *option = Some(args.next().ok_or(usage)?);
    }
    let (Some(model), Some(vad), Some(language), Some(audio)) = (model, vad, language, audio)
    else {
        return Err(usage.into());
    };
    let language = language.to_str().ok_or("Language must be a UTF-8 code")?;
    if language == "auto"
        || !(2..=3).contains(&language.len())
        || !language.bytes().all(|byte| byte.is_ascii_lowercase())
    {
        return Err("Specify one explicit language code supported by the model".into());
    }
    let transcript = transcribe(
        Path::new(&model),
        Path::new(&vad),
        language,
        Path::new(&audio),
    )?;
    io::stdout().lock().write_all(transcript.as_bytes())?;
    Ok(())
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("sayso-tinyasr: {error}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn joins_unicode_words_across_drains() {
        let word = |text: &str, join| Word {
            text: text.into(),
            start: 0.0,
            end: 0.0,
            join,
        };
        let mut transcript = String::new();
        append_pieces(&mut transcript, [vec![word("Привіт", false)]].into_iter());
        append_pieces(
            &mut transcript,
            [vec![word(",", true), word("світе!", false)]].into_iter(),
        );
        assert_eq!(transcript.as_bytes(), "Привіт, світе!".as_bytes());
    }

    #[test]
    fn no_pieces_leave_stdout_empty() {
        let mut transcript = String::new();
        append_pieces(&mut transcript, std::iter::empty());
        assert!(transcript.is_empty());
    }

    #[test]
    fn accepts_only_sayso_wav_format() {
        let spec = WavSpec {
            channels: 1,
            sample_rate: SAMPLE_RATE,
            bits_per_sample: 16,
            sample_format: SampleFormat::Int,
        };
        assert!(validate_wav(spec).is_ok());
        assert!(
            validate_wav(WavSpec {
                channels: 2,
                ..spec
            })
            .is_err()
        );
        assert!(
            validate_wav(WavSpec {
                sample_rate: 44_100,
                ..spec
            })
            .is_err()
        );
        assert!(
            validate_wav(WavSpec {
                bits_per_sample: 24,
                ..spec
            })
            .is_err()
        );
    }
}
