const socket = io();

const status = document.getElementById("status");

const audio = document.getElementById("audio");

socket.on("connect",()=>{

status.innerHTML="Connected";

});

socket.on("play",(data)=>{

audio.src=data.file;

audio.play();

});