/* Camera QR scanner of the "Scan a bike" page (jsQR). Without a camera the page still has the code field. */
(function () {
  "use strict";
  var box = document.getElementById("qr-scanner");
  if (!box || typeof jsQR === "undefined" || !navigator.mediaDevices) return;
  box.hidden = false;

  var video = document.getElementById("qr-video"), placeholder = document.getElementById("qr-placeholder");
  var status = document.getElementById("qr-status"), toggle = document.getElementById("qr-toggle");
  var canvas = document.createElement("canvas"), context = canvas.getContext("2d", { willReadFrequently: true });
  var stream = null;

  // Only the bike's path is used, on this site: a QR code can never send the customer to another website.
  function bikePath(text) {
    var match = /\/rentals\/bikes\/\d+\/scan\/$/.exec(text.trim());
    return match ? match[0] : null;
  }

  function stop(message) {
    if (stream) stream.getTracks().forEach(function (track) { track.stop(); });
    stream = null;
    video.hidden = true;
    placeholder.hidden = false;
    toggle.textContent = "Open the camera";
    status.textContent = message;
  }

  function read() {
    if (!stream) return;
    if (video.readyState === video.HAVE_ENOUGH_DATA) {
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      context.drawImage(video, 0, 0);
      var image = context.getImageData(0, 0, canvas.width, canvas.height);
      var code = jsQR(image.data, image.width, image.height, { inversionAttempts: "dontInvert" });
      if (code && code.data) {
        var path = bikePath(code.data);
        if (path) {
          stop("Bike found, opening…");
          window.location.assign(path);
          return;
        }
        status.textContent = "This isn't a SmartBike code. Scan the label on the bike's frame.";
      }
    }
    setTimeout(read, 150);
  }

  toggle.addEventListener("click", function () {
    if (stream) { stop("The camera is off."); return; }
    toggle.disabled = true;
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false }).then(function (media) {
      stream = media;
      video.srcObject = media;
      video.hidden = false;
      placeholder.hidden = true;
      toggle.textContent = "Close the camera";
      status.textContent = "Looking for a QR code…";
      return video.play().then(read);
    }).catch(function () {
      stop("The camera can't be used. Allow it in your browser, or type the bike code below.");
    }).finally(function () { toggle.disabled = false; });
  });
  window.addEventListener("pagehide", function () { if (stream) stop("The camera is off."); });
})();
