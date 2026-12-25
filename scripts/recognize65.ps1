$ErrorActionPreference="Stop"
Add-Type -AssemblyName System.Speech
Add-Type -ReferencedAssemblies ([System.Speech.Recognition.SpeechRecognitionEngine].Assembly.Location) -TypeDefinition @'
using System;
using System.Speech.Recognition;
using System.Speech.AudioFormat;
using System.Text;
using System.Threading;
public static class Listen65 {
    public static void Run(string culture) {
        Console.OutputEncoding = new UTF8Encoding(false);
        using (var engine=new SpeechRecognitionEngine(new System.Globalization.CultureInfo(culture)))
        using (var done=new ManualResetEvent(false)) {
            engine.LoadGrammar(new DictationGrammar());
            engine.EndSilenceTimeout=TimeSpan.FromMilliseconds(380);
            engine.EndSilenceTimeoutAmbiguous=TimeSpan.FromMilliseconds(700);
            engine.SpeechRecognized+=(sender,e)=>{
                if(e.Result.Confidence>=0.45f) Console.WriteLine(e.Result.Text.Replace("\n"," ").Replace("\r"," "));
            };
            engine.RecognizeCompleted+=(sender,e)=>done.Set();
            engine.SetInputToAudioStream(Console.OpenStandardInput(),
                new SpeechAudioFormatInfo(16000,AudioBitsPerSample.Sixteen,AudioChannel.Mono));
            engine.RecognizeAsync(RecognizeMode.Multiple);
            done.WaitOne();
        }
    }
}
'@
[Listen65]::Run("ru-RU")
