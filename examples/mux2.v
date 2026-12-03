module mux2(
  input s, input d0, input d1,
  output y
);
  wire ns, w0, w1;
  not n1(ns, s);
  and a0(w0, d0, ns);
  and a1(w1, d1, s);
  or  o0(y, w0, w1);
endmodule
